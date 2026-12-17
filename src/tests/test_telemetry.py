"""Archive exports use the read-only history interface. No collector or model required."""
import json
import unittest
from unittest.mock import patch
from lab.features.history.commands import dispatch


class Archive:
    def history_list(self, filters):
        self.filters = filters
        return dict(items=[dict(session_id="b"*32, history_status="partial", archive_status="closed"),
                           dict(session_id="a"*32, history_status="saved", archive_status="closed")])

    def history_session(self, sid, generation=None):
        assert sid == "a"*32
        return dict(session_id=sid, generation=1, archive_status="closed", history={"status":"saved"},
                    historical=True, source_name="PRIVATE", generations=[dict(generation=1)],
                    execution_stats={"tokens": dict(completion=21,reported_calls=1,missing_calls=0)})

    def history_trace(self, sid, filters):
        op = dict(id='primary',generation=1,kind='llm.v4_translation',stage='translation',
                  started_at='2026-01-01T13:02:02+00:00',ended_at='2026-01-01T13:02:03+00:00',
                  duration_ms=1000,status='succeeded',details={"input":"PRIVATE"})
        if filters.get('cursor'):
            error = dict(op,id='child',kind='llm.eo_check',parent_id='primary',status='failed',error_type='TimeoutError')
            return dict(items=[dict(operation=op),dict(operation=error)])
        return dict(items=[dict(operation=op)],next_cursor='next')


class TelemetryTests(unittest.TestCase):
    def test_translation_labels_for_current_and_archived_traces(self):
        from lab.features.history.telemetry import MODEL_NAMES
        for version in ('v4','v5'):
            for operation,label in [('reason','Reason'),('translation','Перевод'),('reconcile','Сверка')]:
                self.assertEqual(MODEL_NAMES.get(f'llm.{version}_{operation}'),label)

    def test_no_partial_session_or_costs_in_monthly_export(self):
        from lab.features.history import telemetry as t
        class Mixed(Archive):
            def history_session(self,sid,generation=None):
                return super().history_session("a"*32)
            def history_trace(self,sid,filters):
                if sid=="b"*32:
                    return dict(items=[])
                result=super().history_trace(sid,filters)
                if sid=="c"*32 and filters.get("cursor"):
                    result['items'][-1]['operation'].update(duration_ms=None,status="interrupted")
                return result
        rows,counts=t.read_history(Mixed(),["a"*32,"b"*32,"c"*32])
        self.assertEqual([r["sid"] for r in rows],["a"*32]*2)
        self.assertEqual(counts["completion"],21)
        self.assertEqual(counts["skipped"],2)

    def test_month_keeps_original_dates_and_replays_both_sessions_in_last_hour(self):
        from lab.features.history import telemetry as t
        rows,_=t.read_history(Archive(),["a"*32])
        prior=[dict(r,sid="c"*32,started_at=r["started_at"].replace("2026-01","2025-12"),
                    ended_at=r["ended_at"].replace("2026-01","2025-12")) for r in rows]
        now=t.ns("2026-02-01T13:00:00+00:00")
        data=list(t.batches(rows+prior, {}, "example", now, t.session_bounds(rows+prior)))
        spans=data[0][1]["resourceSpans"][0]["scopeSpans"][0]["spans"]
        roots=[s for s in spans if "parentSpanId" not in s]
        self.assertEqual(2,len(roots))
        self.assertTrue(all(now-3600*10**9<int(s["startTimeUnixNano"])<int(s["endTimeUnixNano"])<now for s in spans))
        self.assertIn("2025-12-01",json.dumps(roots))
        self.assertLess(int(roots[1]["endTimeUnixNano"]),int(roots[0]["endTimeUnixNano"]))

    def test_dashboard_link_covers_long_sessions_even_when_opened_later(self):
        from lab.features.history import telemetry as t
        rows, totals = t.read_history(Archive(), ["a"*32])
        rows[0].update(started_at="2026-01-01T10:02:02+00:00", duration_ms=10801000)
        now = t.ns("2026-02-01T13:00:00+00:00")
        with patch.object(t.time, "time_ns", return_value=now):
            report = t.export(rows, totals, send=False)
        self.assertLess(report["from_ms"], now//10**6 - 10801000)
        self.assertGreaterEqual(report["to_ms"], now//10**6)

    def test_unverified_receiver_never_gets_archive(self):
        from lab.features.history import telemetry as t
        rows,totals=t.read_history(Archive(),["a"*32])
        with patch("lab.features.history.monitoring.ready",return_value=False),patch("urllib.request.OpenerDirector.open") as send:
            with self.assertRaisesRegex(ValueError,"мониторинг"):
                t.export(rows,totals,send=True)
            send.assert_not_called()

    @patch("lab.features.history.monitoring.ready",return_value=True)
    def test_review_and_export(self,_ready):
        engine=Archive()
        args=dict(started_from="2026-01-01T00:00:00Z",started_before="2026-02-01T00:00:00Z")
        with patch('urllib.request.OpenerDirector.open') as send:
            preview=dispatch(engine,'history/telemetry',args)
            send.assert_not_called()
            self.assertEqual((1,1),(preview['sessions'],preview['skipped']))
            self.assertEqual(args['started_before'],engine.filters['started_before'])
            send.return_value.__enter__.return_value.read.return_value=b'{}'
            report=dispatch(engine,'history/telemetry',dict(args,confirm=preview['selection']))
            self.assertEqual(report['operations'],2)
            self.assertEqual(report['failures'],1)
            payloads={}
            for call in send.call_args_list:
                req=call.args[0]
                self.assertTrue(req.full_url.startswith("http://127.0.0.1:14318/v1/"))
                self.assertNotIn(b'PRIVATE',req.data)
                self.assertNotIn(b'a'*32,req.data)
                payloads[req.full_url.split('/')[-1]]=json.loads(req.data)
            spans=payloads['traces']['resourceSpans'][0]['scopeSpans'][0]['spans']
            self.assertEqual(len(spans),3)
            self.assertEqual(spans[2]['parentSpanId'],spans[1]['spanId'])
            self.assertEqual(int(spans[2]['endTimeUnixNano'])-int(spans[2]['startTimeUnixNano']),10**9)
            self.assertIn('2026-01-01T13:02:02',json.dumps(spans))
            self.assertEqual(payloads['logs']['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]['spanId'],spans[2]['spanId'])
            self.assertIn('kadr_archive_llm_p95_ms',json.dumps(payloads['metrics']))

    def test_reject_unsafe_or_changed_selection(self):
        for args in [dict(session_id="a"*32,endpoint='http://example.org'),dict(session_id='bad'),
                     dict(started_from='yesterday'),dict(session_id='a'*32,confirm='stale'),
                     dict(session_id='a'*32,started_before='2026-01-01T00:00:00Z')]:
            with self.assertRaises(ValueError):
                dispatch(Archive(),'history/telemetry',args)

    @patch("lab.features.history.monitoring.ready",return_value=True)
    def test_single_and_partial_success(self,_ready):
        args=dict(session_id="a"*32)
        candidate=dispatch(Archive(),'history/telemetry',args)
        with patch('urllib.request.OpenerDirector.open') as send:
            send.return_value.__enter__.return_value.read.return_value=b'{"partialSuccess":{"rejectedSpans":"1"}}'
            with self.assertRaisesRegex(ValueError,"часть"):
                dispatch(Archive(),'history/telemetry',dict(args,confirm=candidate['selection']))
