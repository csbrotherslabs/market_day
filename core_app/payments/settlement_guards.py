"""MD9.E PostgreSQL financial boundary; migration-owned, not runtime policy."""
SQL = r"""
CREATE FUNCTION md9_e_duty(uid bigint, mid bigint, duty text, oid bigint) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT md9_d_duty(uid,mid,duty,oid) AND NOT EXISTS(
 SELECT 1 FROM core_app_procurementassignment a JOIN core_app_procurementtask t ON t.id=a.task_id
 JOIN core_app_sellerorder s ON s.id=t.seller_order_id WHERE s.order_id=oid AND a.worker_id=uid)
 AND NOT EXISTS(SELECT 1 FROM core_app_deliveryassignment d WHERE d.order_id=oid AND d.driver_id=uid);
$$;
CREATE FUNCTION md9_e_market_duty(uid bigint, mid bigint, duty text) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT 1 FROM core_app_rolegrant g JOIN auth_user u ON u.id=g.user_id
 JOIN core_app_profile p ON p.user_id=u.id JOIN core_app_market m ON m.id=mid
 WHERE g.user_id=uid AND u.is_active AND u.email<>'' AND p.verified_email=u.email AND p.email_verified_at IS NOT NULL
 AND g.role='ADMIN_STAFF' AND g.scope='MARKET' AND g.source='APPROVED' AND g.status='ACTIVE'
 AND g.market_id=mid AND m.active AND m.country_ref_id='GH' AND (g.expires_at IS NULL OR g.expires_at>statement_timestamp())
 AND EXISTS(SELECT 1 FROM core_app_operationalcapability c WHERE c.grant_id=g.id AND c.code='FINANCE_READ')
 AND EXISTS(SELECT 1 FROM core_app_operationalcapability c WHERE c.grant_id=g.id AND c.code=duty)
 AND NOT EXISTS(SELECT 1 FROM core_app_operationalcapability c WHERE c.grant_id=g.id
 AND c.code IN ('FINANCE_PREPARE','FINANCE_REVIEW','FINANCE_AUTHORIZE','FINANCE_RECONCILE') AND c.code<>duty));
$$;
CREATE FUNCTION md9_e_policy_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Retained policy' USING ERRCODE='23514'; END IF;
 PERFORM 1 FROM core_app_market WHERE id=NEW.market_id FOR UPDATE;
 IF NOT (md9_e_market_duty(NEW.prepared_by_id,NEW.market_id,'FINANCE_PREPARE')
 AND md9_e_market_duty(NEW.reviewed_by_id,NEW.market_id,'FINANCE_REVIEW')
 AND md9_e_market_duty(NEW.authorized_by_id,NEW.market_id,'FINANCE_AUTHORIZE'))
 OR NEW.revision<>(SELECT coalesce(max(revision),0)+1 FROM core_app_settlementpolicy WHERE market_id=NEW.market_id)
 THEN RAISE EXCEPTION 'Invalid synthetic policy approval' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_policy BEFORE INSERT OR UPDATE OR DELETE ON core_app_settlementpolicy FOR EACH ROW EXECUTE FUNCTION md9_e_policy_guard();
CREATE FUNCTION md9_e_destination_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Retained destination' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.revoked_at IS NOT NULL OR NOT md9_e_market_duty(NEW.verified_by_id,NEW.market_id,'FINANCE_REVIEW')
   OR NOT EXISTS(SELECT 1 FROM auth_user WHERE id=NEW.beneficiary_id AND is_active)
   THEN RAISE EXCEPTION 'Invalid destination' USING ERRCODE='23514'; END IF;
 ELSE
   IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL OR NEW.revoked_by_id=OLD.beneficiary_id
   OR NOT md9_e_market_duty(NEW.revoked_by_id,NEW.market_id,'FINANCE_REVIEW')
   OR (to_jsonb(NEW)-ARRAY['revoked_at','revoked_by_id'])<>(to_jsonb(OLD)-ARRAY['revoked_at','revoked_by_id'])
   THEN RAISE EXCEPTION 'Invalid destination revocation' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_destination BEFORE INSERT OR UPDATE OR DELETE ON core_app_payoutdestination FOR EACH ROW EXECUTE FUNCTION md9_e_destination_guard();

CREATE FUNCTION md9_e_batch_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p record; o record; allowed boolean;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Retained settlement batch' USING ERRCODE='23514'; END IF;
 SELECT * INTO p FROM core_app_paymentintent WHERE id=NEW.intent_id;
 SELECT * INTO o FROM core_app_order WHERE id=p.order_id FOR UPDATE;
 IF NOT FOUND OR NOT md9_payment_funded(o.id) OR p.state<>'verified' OR o.financial_version<>1
 OR NOT EXISTS(SELECT 1 FROM core_app_settlementpolicy WHERE id=NEW.policy_id AND market_id=o.market_id)
 THEN RAISE EXCEPTION 'Funded original order required' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.state<>'prepared' OR NEW.reviewed_by_id IS NOT NULL OR NEW.authorized_by_id IS NOT NULL
   OR NEW.reviewed_at IS NOT NULL OR NEW.authorized_at IS NOT NULL OR NEW.journal_id IS NOT NULL
   OR NEW.key='00000000-0000-0000-0000-000000000000'
   OR NOT md9_e_duty(NEW.prepared_by_id,o.market_id,'FINANCE_PREPARE',o.id)
   OR EXISTS(SELECT 1 FROM core_app_financialadjustment WHERE intent_id=p.id AND state IN ('requested','prepared','reviewed','approved','submitted','uncertain','failed'))
   OR NEW.total_minor>p.amount_minor-(SELECT coalesce(sum(amount_minor),0) FROM core_app_financialadjustment WHERE intent_id=p.id AND state='confirmed')
   OR (NEW.purpose='settlement' AND (o.status<>'DELIVERED' OR NOT EXISTS(SELECT 1 FROM core_app_qareport WHERE order_id=o.id AND result='APPROVED' AND packed_at IS NOT NULL)
      OR EXISTS(SELECT 1 FROM core_app_orderitem WHERE order_id=o.id AND qty_approved IS DISTINCT FROM qty_requested)
      OR NOT EXISTS(SELECT 1 FROM core_app_deliveryassignment d JOIN core_app_deliveryevidence e ON e.assignment_id=d.id WHERE d.order_id=o.id AND d.status='COMPLETED' AND d.delivered_at IS NOT NULL AND d.handoff_recipient<>'')))
   OR (NEW.purpose='settlement' AND o.fulfillment_version=1 AND NOT EXISTS(
        SELECT 1 FROM core_app_deliveryassignment d JOIN core_app_custodydispatch cd ON cd.assignment_id=d.id AND cd.version=d.dispatch_version
        JOIN core_app_custodyreceipt cr ON cr.dispatch_id=cd.id WHERE d.order_id=o.id AND cd.driver_id=d.driver_id
        AND NOT EXISTS(SELECT 1 FROM core_app_custodyissue ci WHERE ci.dispatch_id=cd.id)))
   OR (NEW.purpose='settlement' AND EXISTS(SELECT 1 FROM core_app_settlementbatch a
      WHERE a.intent_id=p.id AND a.purpose IN ('advance','return') AND a.state<>'rejected'
      AND NOT EXISTS(SELECT 1 FROM core_app_settlementline l JOIN core_app_mockdisbursement t ON t.line_id=l.id WHERE l.batch_id=a.id AND t.journal_id IS NOT NULL)))
   OR (NEW.purpose<>'settlement' AND NOT EXISTS(SELECT 1 FROM core_app_procurementauthorization a JOIN core_app_procurementassignment pa ON pa.id=a.assignment_id
     JOIN core_app_procurementtask t ON t.id=pa.task_id JOIN core_app_sellerorder s ON s.id=t.seller_order_id WHERE a.id=NEW.authorization_id AND s.order_id=o.id))
   THEN RAISE EXCEPTION 'Invalid settlement admission' USING ERRCODE='23514'; END IF;
 ELSE
   allowed := CASE OLD.state
   WHEN 'prepared' THEN NEW.state IN ('reviewed','rejected') AND NEW.reviewed_at>=OLD.created_at AND NEW.reviewed_by_id<>OLD.prepared_by_id
     AND md9_e_duty(NEW.reviewed_by_id,o.market_id,'FINANCE_REVIEW',o.id)
     AND (to_jsonb(NEW)-ARRAY['state','reviewed_at','reviewed_by_id'])=(to_jsonb(OLD)-ARRAY['state','reviewed_at','reviewed_by_id'])
   WHEN 'reviewed' THEN NEW.state IN ('approved','rejected') AND NEW.authorized_at>=OLD.reviewed_at
     AND NEW.authorized_by_id NOT IN (OLD.prepared_by_id,OLD.reviewed_by_id) AND md9_e_duty(NEW.authorized_by_id,o.market_id,'FINANCE_AUTHORIZE',o.id)
     AND (to_jsonb(NEW)-ARRAY['state','authorized_at','authorized_by_id'])=(to_jsonb(OLD)-ARRAY['state','authorized_at','authorized_by_id'])
   WHEN 'approved' THEN NEW.state='posted' AND NEW.purpose='settlement'
     AND (to_jsonb(NEW)-ARRAY['state','journal_id'])=(to_jsonb(OLD)-ARRAY['state','journal_id'])
     AND EXISTS(SELECT 1 FROM core_app_ledgerjournal WHERE id=NEW.journal_id AND kind='settlement' AND posted AND evidence_ref=NEW.id)
   ELSE false END;
   IF allowed IS DISTINCT FROM true THEN RAISE EXCEPTION 'Invalid settlement transition' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_batch BEFORE INSERT OR UPDATE OR DELETE ON core_app_settlementbatch FOR EACH ROW EXECUTE FUNCTION md9_e_batch_guard();

CREATE FUNCTION md9_e_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b record; o record; pol record; expected bigint; beneficiary bigint; v_role text; a record; spend bigint; advanced bigint; returned bigint;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Retained settlement line' USING ERRCODE='23514'; END IF;
 SELECT * INTO b FROM core_app_settlementbatch WHERE id=NEW.batch_id FOR UPDATE;
 SELECT ord.* INTO o FROM core_app_order ord JOIN core_app_paymentintent p ON p.order_id=ord.id WHERE p.id=b.intent_id;
 SELECT * INTO pol FROM core_app_settlementpolicy WHERE id=b.policy_id;
 IF b.state<>'prepared' OR (SELECT count(*) FROM core_app_settlementline WHERE batch_id=b.id)>=b.line_count
 THEN RAISE EXCEPTION 'Closed settlement line set' USING ERRCODE='23514'; END IF;
 IF NEW.kind IN ('seller','fee') AND b.purpose='settlement' AND o.procurement_version=0 AND NEW.authorization_id IS NULL AND NEW.delivery_id IS NULL THEN
   SELECT s.subtotal*100,sp.user_id INTO expected,beneficiary FROM core_app_sellerorder s JOIN core_app_sellerprofile sp ON sp.id=s.seller_id
   WHERE s.id=NEW.seller_order_id AND s.order_id=o.id AND s.stage='READY';
   IF NEW.kind='fee' THEN expected:=(expected*pol.commission_bps+5000)/10000; beneficiary:=NULL;
   ELSE expected:=expected-(expected*pol.commission_bps+5000)/10000; v_role:='seller'; END IF;
 ELSIF NEW.kind='driver' AND b.purpose='settlement' AND NEW.authorization_id IS NULL AND NEW.seller_order_id IS NULL THEN
   SELECT driver_id INTO beneficiary FROM core_app_deliveryassignment WHERE id=NEW.delivery_id AND order_id=o.id AND status='COMPLETED';
   expected:=pol.driver_minor; v_role:='driver';
 ELSIF NEW.kind IN ('reimbursement','offset','errand','advance','return') AND o.procurement_version=1 AND NEW.seller_order_id IS NULL AND NEW.delivery_id IS NULL THEN
   SELECT pa.worker_id,pa.status,pa.closed_at,a1.ceiling,a1.expires_at,a1.id,s.subtotal,t.id AS task_id
     INTO a FROM core_app_procurementauthorization a1 JOIN core_app_procurementassignment pa ON pa.id=a1.assignment_id
     JOIN core_app_procurementtask t ON t.id=pa.task_id JOIN core_app_sellerorder s ON s.id=t.seller_order_id
     WHERE a1.id=NEW.authorization_id AND s.order_id=o.id;
   IF NOT FOUND THEN RAISE EXCEPTION 'Wrong procurement evidence' USING ERRCODE='23514'; END IF;
   SELECT coalesce(sum(r.amount*100),0) INTO spend FROM core_app_procurementcommitment c
     JOIN core_app_procurementreceipt r ON r.commitment_id=c.id JOIN core_app_procurementreceiptreview v ON v.receipt_id=r.id
     WHERE c.authorization_id=a.id AND v.decision='VERIFIED';
   SELECT coalesce(sum(t.amount_minor),0) INTO advanced FROM core_app_settlementbatch b1 JOIN core_app_settlementline l ON l.batch_id=b1.id
     JOIN core_app_mockdisbursement t ON t.line_id=l.id WHERE b1.authorization_id=a.id AND b1.purpose='advance' AND t.journal_id IS NOT NULL;
   SELECT coalesce(sum(t.amount_minor),0) INTO returned FROM core_app_settlementbatch b1 JOIN core_app_settlementline l ON l.batch_id=b1.id
     JOIN core_app_mockdisbursement t ON t.line_id=l.id WHERE b1.authorization_id=a.id AND b1.purpose='return' AND t.journal_id IS NOT NULL;
   beneficiary:=a.worker_id; v_role:='errand';
   IF NEW.kind='advance' AND b.purpose='advance' AND b.authorization_id=a.id AND a.status='ACCEPTED' AND a.closed_at IS NULL AND a.expires_at>statement_timestamp()
      AND o.status IN ('CREATED','SELLER_CONFIRMED') AND NOT EXISTS(SELECT 1 FROM core_app_procurementcommitment WHERE authorization_id=a.id)
      AND NOT EXISTS(SELECT 1 FROM core_app_procurementauthorizationrevocation WHERE authorization_id=a.id)
      AND NEW.amount_minor<=least(a.ceiling,a.subtotal)*100 THEN
      expected:=NEW.amount_minor;
   ELSIF NEW.kind='return' AND b.purpose='return' AND b.authorization_id=a.id AND EXISTS(
       SELECT 1 FROM core_app_procurementhandoff h JOIN core_app_procurementhandoffacceptance ac ON ac.handoff_id=h.id WHERE h.task_id=a.task_id) THEN expected:=advanced-spend;
   ELSIF b.purpose='settlement' AND spend>0 AND spend<=a.subtotal*100 AND advanced-returned<=spend
      AND EXISTS(SELECT 1 FROM core_app_procurementhandoff h JOIN core_app_procurementhandoffacceptance ac ON ac.handoff_id=h.id WHERE h.task_id=a.task_id)
      AND NOT EXISTS(SELECT 1 FROM core_app_procurementcommitment c WHERE c.authorization_id=a.id AND NOT EXISTS(
         SELECT 1 FROM core_app_procurementreceipt r JOIN core_app_procurementreceiptreview v ON v.receipt_id=r.id WHERE r.commitment_id=c.id AND v.decision='VERIFIED'))
   THEN
      IF NEW.kind='offset' THEN expected:=advanced-returned; beneficiary:=NULL;
      ELSIF NEW.kind='reimbursement' THEN expected:=spend-advanced+returned;
      ELSIF NEW.kind='errand' THEN expected:=pol.errand_minor; END IF;
   END IF;
 END IF;
 IF expected IS NULL OR expected<>NEW.amount_minor OR beneficiary IS DISTINCT FROM NEW.beneficiary_id
 OR (beneficiary IS NOT NULL AND NOT EXISTS(SELECT 1 FROM core_app_payoutdestination d WHERE d.id=NEW.destination_id
      AND d.market_id=o.market_id AND d.beneficiary_id=beneficiary AND d.role=v_role AND d.revoked_at IS NULL))
 THEN RAISE EXCEPTION 'Invalid exact settlement line' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_line BEFORE INSERT OR UPDATE OR DELETE ON core_app_settlementline FOR EACH ROW EXECUTE FUNCTION md9_e_line_guard();
CREATE FUNCTION md9_e_batch_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o record; p record; pol record; expected bigint;
BEGIN
 SELECT * INTO p FROM core_app_paymentintent WHERE id=NEW.intent_id;
 SELECT * INTO o FROM core_app_order WHERE id=p.order_id;
 SELECT * INTO pol FROM core_app_settlementpolicy WHERE id=NEW.policy_id;
 IF NEW.purpose='settlement' THEN
   IF o.procurement_version=0 THEN
     expected:=o.subtotal*100+pol.driver_minor;
   ELSE
     SELECT coalesce(sum(r.amount*100),0) INTO expected FROM core_app_procurementreceipt r
       JOIN core_app_procurementreceiptreview v ON v.receipt_id=r.id
       JOIN core_app_procurementcommitment c ON c.id=r.commitment_id
       JOIN core_app_procurementauthorization a ON a.id=c.authorization_id
       JOIN core_app_procurementassignment pa ON pa.id=a.assignment_id
       JOIN core_app_procurementtask t ON t.id=pa.task_id JOIN core_app_sellerorder so ON so.id=t.seller_order_id
       JOIN core_app_procurementhandoff h ON h.task_id=t.id AND h.assignment_id=pa.id
       JOIN core_app_procurementhandoffacceptance ac ON ac.handoff_id=h.id
       WHERE so.order_id=o.id AND v.decision='VERIFIED';
     expected:=expected+pol.driver_minor+pol.errand_minor*(SELECT count(*) FROM core_app_sellerorder WHERE order_id=o.id);
   END IF;
   IF expected<>NEW.total_minor THEN RAISE EXCEPTION 'Incomplete original settlement obligations' USING ERRCODE='23514'; END IF;
 END IF;
 IF (SELECT count(*) FROM core_app_settlementline WHERE batch_id=NEW.id)<>NEW.line_count
 OR (SELECT coalesce(sum(amount_minor),0) FROM core_app_settlementline WHERE batch_id=NEW.id)<>NEW.total_minor
 OR (SELECT coalesce(sum(amount_minor),0) FROM core_app_settlementline WHERE batch_id=NEW.id AND kind IN ('errand','driver'))>o.delivery_fee*100
 OR (NEW.purpose<>'settlement' AND NEW.line_count<>1)
 OR (NEW.purpose='advance' AND (SELECT coalesce(sum(total_minor),0) FROM core_app_settlementbatch WHERE intent_id=p.id AND purpose='advance' AND state<>'rejected')
    >p.amount_minor-(SELECT coalesce(sum(amount_minor),0) FROM core_app_financialadjustment WHERE intent_id=p.id AND state='confirmed'))
 THEN RAISE EXCEPTION 'Invalid settlement line totals' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE CONSTRAINT TRIGGER md9_e_complete AFTER INSERT ON core_app_settlementbatch DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION md9_e_batch_complete();

CREATE FUNCTION md9_e_authorities(b core_app_settlementbatch, oid bigint, mid bigint) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT md9_e_duty(b.prepared_by_id,mid,'FINANCE_PREPARE',oid) AND md9_e_duty(b.reviewed_by_id,mid,'FINANCE_REVIEW',oid)
 AND md9_e_duty(b.authorized_by_id,mid,'FINANCE_AUTHORIZE',oid) AND NOT EXISTS(
 SELECT 1 FROM core_app_financialadjustment WHERE intent_id=b.intent_id AND state IN ('requested','prepared','reviewed','approved','submitted','uncertain','failed'));
$$;
CREATE FUNCTION md9_e_transfer_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE l record; b core_app_settlementbatch; o record;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Retained disbursement' USING ERRCODE='23514'; END IF;
 SELECT * INTO l FROM core_app_settlementline WHERE id=NEW.line_id;
 SELECT * INTO b FROM core_app_settlementbatch WHERE id=l.batch_id;
 SELECT ord.* INTO o FROM core_app_order ord JOIN core_app_paymentintent p ON p.order_id=ord.id WHERE p.id=b.intent_id FOR UPDATE OF ord;
 IF TG_OP='INSERT' THEN
   IF NOT md9_e_authorities(b,o.id,o.market_id) OR NOT md9_payment_funded(o.id)
   OR (b.purpose='settlement' AND b.state<>'posted') OR (b.purpose<>'settlement' AND b.state<>'approved')
   OR l.destination_id IS NULL OR NEW.destination_ref<>l.destination_id OR NEW.amount_minor<>l.amount_minor
   OR NEW.reference<>'mock-transfer-'||replace(l.id::text,'-','') OR NEW.journal_id IS NOT NULL
   OR NOT EXISTS(SELECT 1 FROM core_app_payoutdestination d JOIN auth_user u ON d.beneficiary_id=u.id WHERE d.id=l.destination_id AND d.revoked_at IS NULL AND u.is_active)
   THEN RAISE EXCEPTION 'Invalid synthetic transfer' USING ERRCODE='23514'; END IF;
 ELSE
   IF (to_jsonb(NEW)-ARRAY['status','journal_id'])<>(to_jsonb(OLD)-ARRAY['status','journal_id'])
   OR OLD.journal_id IS NOT NULL
   OR (NEW.status<>OLD.status AND (OLD.status NOT IN ('pending','unknown') OR NEW.status NOT IN ('failed','succeeded') OR NEW.journal_id IS NOT NULL))
   OR (NEW.status=OLD.status AND (NEW.status<>'succeeded' OR NEW.journal_id IS NULL OR NOT EXISTS(
      SELECT 1 FROM core_app_ledgerjournal WHERE id=NEW.journal_id AND posted AND evidence_ref=l.id AND kind=CASE WHEN b.purpose='settlement' THEN 'payout' ELSE b.purpose END)))
   THEN RAISE EXCEPTION 'Invalid synthetic transfer transition' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_transfer BEFORE INSERT OR UPDATE OR DELETE ON core_app_mockdisbursement FOR EACH ROW EXECUTE FUNCTION md9_e_transfer_guard();

ALTER FUNCTION md9_ledger_shape_ok(uuid) RENAME TO md9_e_previous_shape;
CREATE FUNCTION md9_ledger_shape_ok(jid uuid) RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE j record; b core_app_settlementbatch; l record; p record; o record; v_code text; v_ref uuid; v_debit text;
BEGIN
 SELECT * INTO j FROM core_app_ledgerjournal WHERE id=jid;
 IF j.kind NOT IN ('settlement','payout','advance','return') THEN RETURN md9_e_previous_shape(jid); END IF;
 IF j.kind='settlement' THEN SELECT * INTO b FROM core_app_settlementbatch WHERE id=j.evidence_ref;
 ELSE SELECT * INTO l FROM core_app_settlementline WHERE id=j.evidence_ref; SELECT * INTO b FROM core_app_settlementbatch WHERE id=l.batch_id; END IF;
 SELECT * INTO p FROM core_app_paymentintent WHERE id=b.intent_id;
 SELECT * INTO o FROM core_app_order WHERE id=p.order_id;
 IF b.id IS NULL OR (NOT j.posted AND (NOT md9_e_authorities(b,o.id,o.market_id) OR NOT md9_payment_funded(o.id)))
 OR j.idempotency_key<>j.evidence_ref OR j.subject_ref<>o.checkout_quote_id OR j.market_id<>o.market_id
 OR (j.prepared_by_id,j.reviewed_by_id,j.authorized_by_id) IS DISTINCT FROM (b.prepared_by_id,b.reviewed_by_id,b.authorized_by_id)
 OR j.line_count<>(SELECT count(*) FROM core_app_ledgerline WHERE journal_id=jid)
 OR j.total_minor<>(SELECT coalesce(sum(amount_minor),0) FROM core_app_ledgerline WHERE journal_id=jid AND side='D')
 OR j.total_minor<>(SELECT coalesce(sum(amount_minor),0) FROM core_app_ledgerline WHERE journal_id=jid AND side='C')
 OR EXISTS(SELECT 1 FROM core_app_ledgerline x JOIN core_app_ledgeraccount a ON a.id=x.account_id WHERE x.journal_id=jid AND (a.market_id<>j.market_id OR a.currency<>j.currency OR a.synthetic<>j.synthetic))
 THEN RETURN false; END IF;
 IF j.kind='settlement' THEN
   IF b.purpose<>'settlement' OR (b.state<>'approved' AND NOT (j.posted AND b.state='posted' AND b.journal_id=j.id)) OR j.source_id<>p.journal_id OR j.total_minor<>b.total_minor THEN RETURN false; END IF;
   RETURN EXISTS(SELECT 1 FROM core_app_ledgerline x JOIN core_app_ledgeraccount a ON a.id=x.account_id WHERE x.journal_id=jid AND x.side='D' AND a.code='buyer_liability' AND a.subject_ref=j.subject_ref AND x.amount_minor=j.total_minor)
   AND NOT EXISTS(
      (SELECT a.code,a.subject_ref,x.amount_minor FROM core_app_ledgerline x JOIN core_app_ledgeraccount a ON a.id=x.account_id WHERE x.journal_id=jid AND x.side='C')
      EXCEPT
      (SELECT CASE s.kind WHEN 'seller' THEN 'seller_payable' WHEN 'driver' THEN 'delivery_payable' WHEN 'offset' THEN 'procurement_advance' ELSE 'errand_payable' END,
        CASE WHEN s.kind='offset' THEN pa.key ELSE s.id END,s.amount_minor
        FROM core_app_settlementline s LEFT JOIN core_app_procurementauthorization pa ON pa.id=s.authorization_id WHERE s.batch_id=b.id AND s.kind<>'fee'
       UNION ALL SELECT 'platform_revenue','00000000-0000-0000-0000-000000000000'::uuid,sum(amount_minor)::bigint FROM core_app_settlementline WHERE batch_id=b.id AND kind='fee' HAVING count(*)>0));
 END IF;
 IF NOT EXISTS(SELECT 1 FROM core_app_mockdisbursement WHERE line_id=l.id AND status='succeeded' AND (journal_id IS NULL OR (j.posted AND journal_id=j.id)) AND amount_minor=j.total_minor)
 OR j.line_count<>2 OR j.total_minor<>l.amount_minor THEN RETURN false; END IF;
 IF j.kind='payout' AND b.state='posted' AND b.purpose='settlement' AND j.source_id=b.journal_id THEN
   v_code:=CASE l.kind WHEN 'seller' THEN 'seller_payable' WHEN 'driver' THEN 'delivery_payable' WHEN 'errand' THEN 'errand_payable' WHEN 'reimbursement' THEN 'errand_payable' END;
   v_ref:=l.id; v_debit:='D';
 ELSIF j.kind=b.purpose AND j.kind IN ('advance','return') AND b.state='approved' AND j.source_id=p.journal_id THEN
   v_code:='procurement_advance'; SELECT key INTO v_ref FROM core_app_procurementauthorization WHERE id=l.authorization_id;
   v_debit:=CASE WHEN j.kind='return' THEN 'C' ELSE 'D' END;
 ELSE RETURN false; END IF;
 RETURN EXISTS(SELECT 1 FROM core_app_ledgerline x JOIN core_app_ledgeraccount a ON a.id=x.account_id WHERE x.journal_id=jid AND x.side=v_debit AND a.code=v_code AND a.subject_ref=v_ref)
 AND EXISTS(SELECT 1 FROM core_app_ledgerline x JOIN core_app_ledgeraccount a ON a.id=x.account_id WHERE x.journal_id=jid AND x.side<>v_debit AND a.code='provider_clearing');
END; $$;
CREATE FUNCTION md9_e_journal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.kind='reversal' AND EXISTS(SELECT 1 FROM core_app_ledgerjournal WHERE id=NEW.reversal_of_id AND kind IN ('settlement','payout','advance','return'))
 THEN RAISE EXCEPTION 'Reconcile retained transfer, never generic reversal' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_journal BEFORE INSERT OR UPDATE ON core_app_ledgerjournal FOR EACH ROW EXECUTE FUNCTION md9_e_journal_guard();
CREATE FUNCTION md9_e_journal_link() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.kind='settlement' AND NOT EXISTS(SELECT 1 FROM core_app_settlementbatch WHERE id=NEW.evidence_ref AND journal_id=NEW.id AND state='posted')
 OR NEW.kind IN ('payout','advance','return') AND NOT EXISTS(SELECT 1 FROM core_app_mockdisbursement WHERE line_id=NEW.evidence_ref AND journal_id=NEW.id)
 THEN RAISE EXCEPTION 'Unlinked settlement journal' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE CONSTRAINT TRIGGER md9_e_link AFTER INSERT ON core_app_ledgerjournal DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION md9_e_journal_link();
CREATE FUNCTION md9_e_refund_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM 1 FROM core_app_order o JOIN core_app_paymentintent p ON p.order_id=o.id JOIN core_app_financialadjustment a ON a.intent_id=p.id
 WHERE a.id=NEW.adjustment_id FOR UPDATE OF o;
 IF EXISTS(SELECT 1 FROM core_app_settlementbatch b JOIN core_app_financialadjustment a ON a.intent_id=b.intent_id WHERE a.id=NEW.adjustment_id AND b.state<>'rejected')
 THEN RAISE EXCEPTION 'Settlement or advance requires reconciliation before refund' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_e_refund BEFORE INSERT ON core_app_mockrefund FOR EACH ROW EXECUTE FUNCTION md9_e_refund_guard();
"""
