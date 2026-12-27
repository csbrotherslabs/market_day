"""Read-only MD7 route, capacity and communication evidence reconciliation."""
import hashlib
import json
import re
from collections import Counter, defaultdict
from uuid import uuid5, NAMESPACE_URL
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from core_app.dispatch_routes import _sequence, _point, MAX_ORDERS, job_state
from core_app.dispatch_capacity import load
from core_app.geo import Coordinate
from core_app.models import DispatchRun, DriverDispatchCapacity, DeliveryCommunication
from core_app.management.commands.check_geospatial_integrity import enabled_guards, preflight

GUARDS = {("core_app_"+table,"md7_"+name+"_immutable","md7_route_immutable",27,False)
          for table,name in (("dispatchrun","run"),("dispatchjob","job"),("dispatchrouterevision","revision"))}
GUARDS |= {("core_app_"+table,"md7_"+name+"_guard","md7_"+name+"_guard",7,False)
           for table,name in (("dispatchrun","run"),("dispatchjob","job"),("dispatchrouterevision","revision"))}
GUARDS.add(("core_app_deliverycommunication","md7_message_guard","md7_message_guard",31,False))


def route_valid(run, jobs, rows):
    try:
        origin = Coordinate(run.pickup_latitude,run.pickup_longitude)
        if not rows or not 1<=len(jobs)<=MAX_ORDERS: return False
        points = {j.pk:_point(j.dispatch.assignment.order) for j in jobs}
        previous=set(points)
        for i,r in enumerate(rows,1):
            seq = r.job_sequence
            if (r.revision!=i or not isinstance(seq,list) or not seq or
                any(type(k) is not int or k not in points for k in seq) or len(set(seq))!=len(seq) or
                (i==1 and (r.reason!="INITIAL" or set(seq)!=set(points) or r.actor_id!=run.dispatcher_id
                           or r.key!=uuid5(NAMESPACE_URL,f"md7-route:{run.key}"))) or
                (i>1 and (r.reason not in ("RECALCULATE","RECOVERY") or not set(seq)<=previous
                          or (r.reason=="RECALCULATE" and set(seq)!=set(points))))):
                return False
            expected,distance = _sequence(origin,{k:points[k] for k in seq})
            if seq!=expected or r.distance_m!=distance: return False
            previous=set(seq)
        return True
    except (ValidationError, ValueError, TypeError, ArithmeticError, AttributeError):
        return False


class Command(BaseCommand):
    help = "Reconcile immutable dispatch runs, route revisions, current capacity and communication evidence."
    def add_arguments(self, parser):
        parser.add_argument("--require-postgresql",action="store_true")

    def handle(self,*args,**opts):
        preflight(opts["require_postgresql"])
        errors,review=Counter(),Counter()
        active=defaultdict(set)
        runs=jobs_count=revisions=messages=0
        for run in DispatchRun.objects.select_related("pickup").iterator():
            runs+=1
            pickup=run.pickup
            if (pickup.market_id!=run.market_id or pickup.kind not in ("QA","COLLECTION")
                or pickup.country_id!="GH" or run.driver_id==run.dispatcher_id or
                not re.fullmatch("[a-f0-9]{64}",run.request_digest) or pickup.revision<run.pickup_revision):
                errors["invalid dispatch pickup or identity"]+=1
            if pickup.revision==run.pickup_revision:
                errors["inconsistent pickup snapshot"]+= (pickup.latitude,pickup.longitude)!=(run.pickup_latitude,run.pickup_longitude)
            else:
                review["changed pickup references"]+=1
            jobs=list(run.jobs.select_related("dispatch__assignment__order","dispatch__release__manifest","dispatch__issue","dispatch__offer"))
            rows=list(run.routes.order_by("revision"))
            jobs_count+=len(jobs);revisions+=len(rows)
            actors=set()
            order_ids=set()
            quoted_revisions=[]
            for j in jobs:
                d=j.dispatch
                order=d.assignment.order
                actors.add(d.release.actor_id)
                if (d.driver_id!=run.driver_id or d.dispatcher_id!=run.dispatcher_id or order.market_id!=run.market_id
                    or j.package_count!=d.release.manifest.packages.count() or j.package_count<1
                    or d.key!=uuid5(NAMESPACE_URL,f"md7:{run.key}:{order.pk}") or order.pk in order_ids):
                    errors["invalid dispatch job evidence"]+=1
                order_ids.add(order.pk)
                events=list(order.lifecycle_events.filter(action="DISPATCH").order_by("revision")
                            .values_list("revision","actor_id_snapshot")[d.version-1:d.version])
                if len(events)!=1 or events[0][1]!=run.dispatcher_id:
                    errors["missing dispatch lifecycle evidence"]+=1
                else:
                    quoted_revisions.append((order.pk,events[0][0]-1))
                if job_state(j) in ("PENDING","IN_PROGRESS","HELD"): active[run.driver_id].add(run.pk)
            digest=hashlib.sha256(json.dumps([run.market_id,run.driver_id,run.pickup_id,
                run.pickup_revision,sorted(quoted_revisions)]).encode()).hexdigest()
            errors["inconsistent dispatch request digest"]+=digest!=run.request_digest
            errors["invalid common QA release group"]+=len(actors)!=1
            errors["invalid route sequence or distance"]+=not route_valid(run,jobs,rows)
        errors["drivers with overlapping active runs"]=sum(len(v)>1 for v in active.values())
        for cap in DriverDispatchCapacity.objects.iterator():
            orders,packages,known=load(cap.driver_id)
            errors["invalid configured active capacity"]+=not known or orders>cap.max_orders or packages>cap.max_packages
        previous={}
        counts=Counter()
        for msg in DeliveryCommunication.objects.select_related("dispatch__assignment__order","dispatch__receipt","dispatch__decision").order_by("dispatch_id","role","created_at","pk").iterator():
            messages+=1
            d=msg.dispatch
            order=d.assignment.order
            receipt=getattr(d,"receipt",None)
            decision=getattr(d,"decision",None)
            choices=dict(DeliveryCommunication.BUYER_CODES if msg.role=="BUYER" else DeliveryCommunication.DRIVER_CODES if msg.role=="DRIVER" else ())
            sender=order.buyer_id if msg.role=="BUYER" else d.driver_id
            key=(d.pk,msg.role)
            counts[key]+=1
            if (msg.sender_id!=sender or msg.code not in choices or not receipt or
                receipt.actor_id!=d.driver_id or receipt.created_at>msg.created_at or not decision or not decision.accepted
                or not order.lifecycle_events.filter(action="DRIVER_OUT",to_status="OUT_FOR_DELIVERY",
                    actor_id_snapshot=d.driver_id,created_at__gte=receipt.created_at,created_at__lte=msg.created_at).exists()):
                errors["invalid communication evidence"]+=1
            if key in previous and (msg.created_at-previous[key]).total_seconds()<20:
                errors["communication cooldown violations"]+=1
            previous[key]=msg.created_at
        errors["communication role limits exceeded"]=sum(n>12 for n in counts.values())
        if connection.vendor=="postgresql":
            errors["missing logistics guards"]=len(GUARDS-enabled_guards())
        self.stdout.write(f"Dispatch runs: {runs}; jobs: {jobs_count}; route revisions: {revisions}; communications: {messages}.")
        for key,n in sorted(errors.items()): self.stdout.write(f"{key}: {n}")
        for key,n in sorted(review.items()): self.stdout.write(f"Review only — {key}: {n}")
        if any(errors.values()):
            raise CommandError("Delivery integrity failed. No data changed.")
        self.stdout.write("Retained delivery integrity passed. Ephemeral telemetry, route quality and physical delivery are not certified.")
