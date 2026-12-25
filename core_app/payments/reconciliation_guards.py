"""Migration-owned PostgreSQL snapshot and independent decision guards."""
SQL = r"""
CREATE VIEW md9_f_internal AS
 SELECT p.id AS key,'collection'::text AS op,p.amount_minor AS amount,p.currency,o.market_id,o.id AS order_id,
 'mock-'||replace(p.id::text,'-','') AS reference,p.state AS state,p.journal_id AS journal,
 coalesce(c.created_at,p.created_at) AS occurred
 FROM core_app_paymentintent p JOIN core_app_order o ON o.id=p.order_id LEFT JOIN core_app_mockcollection c ON c.intent_id=p.id
 WHERE c.intent_id IS NOT NULL OR p.state IN ('pending','uncertain','verified','failed')
 UNION ALL
 SELECT a.id,'refund',a.amount_minor,'GHS',o.market_id,o.id,
 'mock-refund-'||replace(a.id::text,'-',''),a.state,a.journal_id,coalesce(r.created_at,a.created_at)
 FROM core_app_financialadjustment a JOIN core_app_paymentintent p ON p.id=a.intent_id JOIN core_app_order o ON o.id=p.order_id
 LEFT JOIN core_app_mockrefund r ON r.adjustment_id=a.id WHERE r.adjustment_id IS NOT NULL OR a.state IN ('submitted','uncertain','confirmed','failed')
 UNION ALL
 SELECT l.id,CASE WHEN b.purpose='settlement' THEN 'payout' ELSE b.purpose END,l.amount_minor,'GHS',o.market_id,o.id,
 'mock-transfer-'||replace(l.id::text,'-',''),'submitted',t.journal_id,t.created_at
 FROM core_app_mockdisbursement t JOIN core_app_settlementline l ON l.id=t.line_id JOIN core_app_settlementbatch b ON b.id=l.batch_id
 JOIN core_app_paymentintent p ON p.id=b.intent_id JOIN core_app_order o ON o.id=p.order_id;

CREATE VIEW md9_f_provider AS
 SELECT c.intent_id AS key,'collection'::text AS op,c.amount_minor AS amount,c.currency,c.reference,c.status,o.market_id,c.created_at AS occurred
 FROM core_app_mockcollection c JOIN core_app_paymentintent p ON p.id=c.intent_id JOIN core_app_order o ON o.id=p.order_id
 UNION ALL
 SELECT r.adjustment_id,'refund',r.amount_minor,r.currency,r.reference,r.status,o.market_id,r.created_at
 FROM core_app_mockrefund r JOIN core_app_financialadjustment a ON a.id=r.adjustment_id JOIN core_app_paymentintent p ON p.id=a.intent_id JOIN core_app_order o ON o.id=p.order_id
 UNION ALL
 SELECT t.line_id,CASE WHEN b.purpose='settlement' THEN 'payout' ELSE b.purpose END,t.amount_minor,t.currency,t.reference,t.status,o.market_id,t.created_at
 FROM core_app_mockdisbursement t JOIN core_app_settlementline l ON l.id=t.line_id JOIN core_app_settlementbatch b ON b.id=l.batch_id
 JOIN core_app_paymentintent p ON p.id=b.intent_id JOIN core_app_order o ON o.id=p.order_id;

CREATE FUNCTION md9_f_internal_snapshot(mid bigint, lo timestamptz, hi timestamptz) RETURNS jsonb LANGUAGE sql STABLE AS $$
 SELECT coalesce(jsonb_agg(to_jsonb(z) ORDER BY z.key),'[]'::jsonb) FROM (
 SELECT key,op,amount,currency,reference,state,journal FROM md9_f_internal WHERE market_id=mid AND occurred>=lo AND occurred<hi ORDER BY key LIMIT 501) z;
$$;
CREATE FUNCTION md9_f_statement_snapshot(mid bigint, lo timestamptz, hi timestamptz) RETURNS jsonb LANGUAGE sql STABLE AS $$
 SELECT coalesce(jsonb_agg(to_jsonb(z) ORDER BY z.key),'[]'::jsonb) FROM (
 SELECT key,op,amount,currency,reference,status FROM md9_f_provider WHERE market_id=mid AND occurred>=lo AND occurred<hi ORDER BY key LIMIT 501) z;
$$;
CREATE FUNCTION md9_f_ledger_snapshot(mid bigint, lo timestamptz, hi timestamptz) RETURNS jsonb LANGUAGE sql STABLE AS $$
 SELECT coalesce(jsonb_agg(to_jsonb(z) ORDER BY z.key),'[]'::jsonb) FROM (
 SELECT j.evidence_ref AS key,j.id AS journal,j.kind AS op,j.total_minor AS amount,j.currency,j.posted,
 md9_ledger_shape_ok(j.id) AS shape FROM core_app_ledgerjournal j WHERE j.market_id=mid AND (j.kind IN ('collection','refund','payout','advance','return') OR (j.kind='reversal' AND EXISTS(SELECT 1 FROM core_app_ledgerline ll JOIN core_app_ledgeraccount aa ON aa.id=ll.account_id WHERE ll.journal_id=j.id AND aa.code='provider_clearing'))) AND
 (EXISTS(SELECT 1 FROM md9_f_internal i WHERE i.market_id=mid AND i.occurred>=lo AND i.occurred<hi AND i.key=j.evidence_ref)
 OR (j.created_at>=lo AND j.created_at<hi AND NOT EXISTS(SELECT 1 FROM md9_f_internal i WHERE i.key=j.evidence_ref)))
 ORDER BY j.evidence_ref LIMIT 501) z;
$$;
CREATE FUNCTION md9_f_statement_valid(s jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
 SELECT jsonb_typeof(s)='array' AND jsonb_array_length(s)<=500
 AND (SELECT count(*)=count(DISTINCT v->>'key') FROM jsonb_array_elements(s) v)
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(s) v WHERE
   jsonb_typeof(v)<>'object' OR (SELECT count(*) FROM jsonb_object_keys(v))<>6
   OR NOT (v ?& ARRAY['key','op','amount','currency','reference','status'])
   OR coalesce(v->>'key','') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
   OR v->>'key'='00000000-0000-0000-0000-000000000000'
   OR coalesce(v->>'op','') NOT IN ('collection','refund','payout','advance','return')
   OR coalesce(v->>'status','') NOT IN ('succeeded','failed','pending','unknown')
   OR coalesce(v->>'reference','') !~ '^mock-(refund-|transfer-)?[0-9a-f]{32}$'
   OR coalesce(v->>'currency','') !~ '^[A-Z]{3}$'
   OR jsonb_typeof(v->'amount')<>'number' OR coalesce(v->>'amount','') !~ '^[1-9][0-9]{0,9}$');
$$;
CREATE FUNCTION md9_f_match(i jsonb,s jsonb,l jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
 WITH ii AS (SELECT v->>'key' AS k,v FROM jsonb_array_elements(i) v),
 ss AS (SELECT v->>'key' AS k,v FROM jsonb_array_elements(s) v),
 ll AS (SELECT v->>'key' AS k,v FROM jsonb_array_elements(l) v),
 rows AS (SELECT coalesce(ii.k,ss.k,ll.k) AS key,ii.v AS internal,ss.v AS statement,ll.v AS ledger,
 CASE WHEN ii.v IS NULL THEN 'orphan'
 WHEN ss.v IS NULL THEN 'missing_statement'
 WHEN (ii.v->>'op',ii.v->>'reference',ii.v->>'amount',ii.v->>'currency') IS DISTINCT FROM
      (ss.v->>'op',ss.v->>'reference',ss.v->>'amount',ss.v->>'currency') THEN 'terms_mismatch'
 WHEN ss.v->>'status' IN ('pending','unknown') THEN 'unresolved_provider'
 WHEN ss.v->>'status'='failed' THEN
   CASE WHEN ll.v IS NOT NULL OR ii.v->>'journal' IS NOT NULL THEN 'unexpected_journal'
   WHEN ii.v->>'state' IN ('failed','closed') THEN
      CASE WHEN ii.v->>'op'='refund' AND ii.v->>'state'='failed' THEN 'failed_hold' ELSE 'matched_no_cash' END
   ELSE 'failed_hold' END
 WHEN ll.v IS NULL OR ii.v->>'journal' IS NULL THEN 'missing_journal'
 WHEN (ii.v->>'journal',ii.v->>'op',ii.v->>'amount',ii.v->>'currency') IS DISTINCT FROM
      (ll.v->>'journal',ll.v->>'op',ll.v->>'amount',ll.v->>'currency')
      OR ll.v->>'posted' IS DISTINCT FROM 'true' OR ll.v->>'shape' IS DISTINCT FROM 'true' THEN 'journal_mismatch'
 WHEN (ii.v->>'op'='collection' AND ii.v->>'state'<>'verified') OR
      (ii.v->>'op'='refund' AND ii.v->>'state'<>'confirmed') THEN 'state_mismatch'
 ELSE 'matched' END AS result
 FROM ii FULL JOIN ss ON ii.k=ss.k FULL JOIN ll ON coalesce(ii.k,ss.k)=ll.k)
 SELECT coalesce(jsonb_agg(to_jsonb(rows) ORDER BY key),'[]'::jsonb) FROM rows;
$$;
CREATE FUNCTION md9_f_scope(uid bigint, mid bigint,duty text,lo timestamptz,hi timestamptz) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT md9_e_market_duty(uid,mid,duty) AND NOT EXISTS(
 SELECT 1 FROM md9_f_internal i WHERE i.market_id=mid AND i.occurred>=lo AND i.occurred<hi
 AND NOT md9_e_duty(uid,mid,duty,i.order_id));
$$;
CREATE FUNCTION md9_f_capture_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Retained reconciliation evidence' USING ERRCODE='23514'; END IF;
 IF NEW.window_end-NEW.window_start>interval '31 days' OR NEW.captured_at>statement_timestamp()
 OR NEW.window_end>statement_timestamp() OR NEW.digest !~ '^[0-9a-f]{64}$'
 OR NOT md9_f_scope(NEW.captured_by_id,NEW.market_id,'FINANCE_RECONCILE',NEW.window_start,NEW.window_end)
 OR NOT md9_f_statement_valid(NEW.statement)
 OR NEW.internal<>md9_f_internal_snapshot(NEW.market_id,NEW.window_start,NEW.window_end)
 OR NEW.ledger<>md9_f_ledger_snapshot(NEW.market_id,NEW.window_start,NEW.window_end)
 OR jsonb_array_length(NEW.internal)>500 OR jsonb_array_length(NEW.ledger)>500
 OR NEW.results<>md9_f_match(NEW.internal,NEW.statement,NEW.ledger)
 THEN RAISE EXCEPTION 'Invalid reconciliation evidence or scope' USING ERRCODE='23514'; END IF;
 IF NEW.predecessor_id IS NOT NULL AND NOT EXISTS(
 SELECT 1 FROM core_app_reconciliationrun p JOIN core_app_reconciliationdecision d ON d.run_id=p.id
 WHERE p.id=NEW.predecessor_id AND p.market_id=NEW.market_id AND p.window_start=NEW.window_start AND p.window_end=NEW.window_end
 AND p.captured_at<NEW.captured_at AND d.decision='investigate')
 THEN RAISE EXCEPTION 'Invalid reconciliation follow-up' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_f_capture BEFORE INSERT OR UPDATE OR DELETE ON core_app_reconciliationrun FOR EACH ROW EXECUTE FUNCTION md9_f_capture_guard();

CREATE FUNCTION md9_f_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Retained reconciliation decision' USING ERRCODE='23514'; END IF;
 SELECT * INTO r FROM core_app_reconciliationrun WHERE id=NEW.run_id FOR UPDATE;
 IF NEW.reviewer_id=r.captured_by_id OR NEW.created_at<r.captured_at OR NEW.created_at>statement_timestamp()
 OR NOT md9_f_scope(NEW.reviewer_id,r.market_id,'FINANCE_REVIEW',r.window_start,r.window_end)
 OR (NEW.decision='closed' AND (jsonb_array_length(r.results)=0
 OR r.statement<>md9_f_statement_snapshot(r.market_id,r.window_start,r.window_end)
 OR r.internal<>md9_f_internal_snapshot(r.market_id,r.window_start,r.window_end)
 OR r.ledger<>md9_f_ledger_snapshot(r.market_id,r.window_start,r.window_end)
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(r.results) v WHERE v->>'result' NOT IN ('matched','matched_no_cash'))
 OR EXISTS(SELECT 1 FROM core_app_reconciliationrun p CROSS JOIN LATERAL jsonb_array_elements(p.results) x
    WHERE p.id=r.predecessor_id AND x->>'result' NOT IN ('matched','matched_no_cash')
    AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(r.results) y WHERE y->>'key'=x->>'key' AND y->>'result' IN ('matched','matched_no_cash')))))
 THEN RAISE EXCEPTION 'Independent exact nonempty reconciliation required' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER md9_f_review BEFORE INSERT OR UPDATE OR DELETE ON core_app_reconciliationdecision FOR EACH ROW EXECUTE FUNCTION md9_f_review_guard();
"""

NOTICES = r"""
CREATE VIEW md9_f_notice AS
 SELECT l.id AS source_id,j.created_at AS observed_at,o.buyer_id AS recipient_id,o.id AS order_id,'buyer'::text AS role
 FROM core_app_ledgerline l JOIN core_app_ledgeraccount a ON a.id=l.account_id JOIN core_app_ledgerjournal j ON j.id=l.journal_id
 JOIN core_app_paymentintent p ON p.journal_id=j.id JOIN core_app_order o ON o.id=p.order_id
 WHERE j.posted AND j.kind='collection' AND a.code='provider_clearing'
 UNION ALL
 SELECT l.id,j.created_at,o.buyer_id,o.id,'buyer'
 FROM core_app_ledgerline l JOIN core_app_ledgeraccount a ON a.id=l.account_id JOIN core_app_ledgerjournal j ON j.id=l.journal_id
 JOIN core_app_financialadjustment f ON f.journal_id=j.id JOIN core_app_paymentintent p ON p.id=f.intent_id JOIN core_app_order o ON o.id=p.order_id
 WHERE j.posted AND j.kind='refund' AND a.code='provider_clearing'
 UNION ALL
 SELECT l.id,j.created_at,sl.beneficiary_id,o.id,CASE WHEN sl.kind='seller' THEN 'seller' WHEN sl.kind='driver' THEN 'driver' ELSE 'errand' END
 FROM core_app_ledgerline l JOIN core_app_ledgeraccount a ON a.id=l.account_id JOIN core_app_ledgerjournal j ON j.id=l.journal_id
 JOIN core_app_mockdisbursement t ON t.journal_id=j.id JOIN core_app_settlementline sl ON sl.id=t.line_id
 JOIN core_app_settlementbatch b ON b.id=sl.batch_id JOIN core_app_paymentintent p ON p.id=b.intent_id JOIN core_app_order o ON o.id=p.order_id
 WHERE j.posted AND j.kind IN ('payout','advance','return') AND a.code='provider_clearing';
ALTER FUNCTION md8_notice_source_ok(core_app_businessnotification) RENAME TO md9_f_previous_notice_source;
CREATE FUNCTION md8_notice_source_ok(n core_app_businessnotification) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT CASE WHEN n.kind='finance_update' THEN EXISTS(SELECT 1 FROM md9_f_notice f WHERE f.source_id=n.source_id AND f.observed_at=n.observed_at AND f.recipient_id=n.recipient_id)
 ELSE md9_f_previous_notice_source(n) END;
$$;
"""
