"""展品到场安排导入：批量登记、时段匹配、幂等重传、凭据与调度回执测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services.arrival import arrival_service
from app.services import service_for
from app.store import store


def _reset_arrival_state():
    """每个用例从确定的种子状态出发：恢复甲/丙名额与乙运输单待确认。"""
    seed_by_id = {
        1: {"status": "待卸货", "pending": False, "abnormal": False,
            "运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
            "预计到场时间": "2026-09-15 09:00", "卸货时段": "SLOT-0915-A",
            "名额编号": "ARRV-0001", "车牌号": "沪A·12345", "凭据编号": "UNLD-0001",
            "凭据状态": "有效", "登记来源": "现场登记", "导入批次": "",
            "负责人": "王运营", "备注说明": "甲 已有入场名额",
            "_transport_id": 1, "_schedule_id": 1, "_candidate_slots": [], "_invalid_reason": ""},
        2: {"status": "待核验", "pending": True, "abnormal": True,
            "运输单号": "TRAN-0003", "布展场次": "2026秋季科技文化博览会-日场",
            "预计到场时间": "2026-09-22 09:00", "卸货时段": "SLOT-0915-A",
            "名额编号": "ARRV-0002", "车牌号": "沪B·67890", "凭据编号": "UNLD-0002",
            "凭据状态": "无效", "登记来源": "现场登记", "导入批次": "",
            "负责人": "王运营", "备注说明": "丙 预计到场时间超出排期窗口，凭据无效",
            "_transport_id": 3, "_schedule_id": 1, "_candidate_slots": [],
            "_invalid_reason": "预计到场时间 2026-09-22 超出布展排期窗口 2026-09-10 至 2026-09-20"},
    }
    rows = store.rows("arrival")
    rows.clear()
    for rid, values in seed_by_id.items():
        row = {"id": rid}
        row.update(values)
        rows.append(row)
    transport = store.find("transport", 4)
    transport["status"] = "待确认"
    transport["pending"] = True
    store.rows("_import_batch").clear()
    store._id_counters["arrival"] = 2
    store._id_counters["_import_batch"] = 0


class TestImportLocatesUniqueTransportAndSession(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_each_row_must_resolve_unique_transport_and_session(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
            {"运输单号": "TRAN-9999", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
            {"运输单号": "TRAN-0001", "布展场次": "不存在的场次",
             "预计到场时间": "2026-09-15 09:00"},
        ])
        self.assertEqual(receipt["rows"][0]["result"], "ok")
        self.assertEqual(receipt["rows"][1]["result"], "missing_transport")
        self.assertEqual(receipt["rows"][2]["result"], "missing_schedule")
        self.assertTrue(receipt["rows"][2]["missing_records"])


class TestJiaRescheduleLandsInTwoSlots(unittest.TestCase):
    """甲已有名额但更正预计到场时间，新时间同时落在两个可卸货时段。"""

    def setUp(self):
        _reset_arrival_state()

    def test_reschedule_is_flagged_ambiguous_and_keeps_original_slot(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00"},
        ])
        row = receipt["rows"][0]
        self.assertEqual(row["result"], "ambiguous_slot")
        self.assertEqual(sorted(row["candidate_slot_codes"]), ["SLOT-0915-A", "SLOT-0915-B"])
        # 保留原名额所在时段，不额外占用第二个时段。
        self.assertEqual(row["slot_codes"], ["SLOT-0915-A"])
        self.assertEqual(row["凭据状态"], "待确认")
        self.assertEqual(row["action"], "updated")

        arrival = store.find("arrival", 1)
        self.assertEqual(arrival["预计到场时间"], "2026-09-15 11:00")
        self.assertEqual(arrival["卸货时段"], "SLOT-0915-A")
        self.assertEqual(arrival["凭据状态"], "待确认")

    def test_receipt_records_associated_slots_for_jia(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00"},
        ])
        reopened = arrival_service.get_receipt(receipt["batch_id"])
        jia = reopened["rows"][0]
        self.assertEqual(jia["associated_slots"], ["SLOT-0915-A", "SLOT-0915-B"])
        self.assertEqual([s["时段编号"] for s in jia["candidate_slots"]],
                         ["SLOT-0915-A", "SLOT-0915-B"])

    def test_ambiguous_time_credential_cannot_be_used_for_unloading(self):
        arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00"},
        ])
        entry, message = arrival_service.run_action(1, "办理卸货")
        self.assertIsNone(entry)
        self.assertIn("时段", message)

    def test_specifying_slot_resolves_ambiguity_without_extra_occupancy(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00", "卸货时段": "SLOT-0915-B"},
        ])
        row = receipt["rows"][0]
        self.assertEqual(row["result"], "ok")
        self.assertEqual(row["slot_codes"], ["SLOT-0915-B"])
        self.assertEqual(row["凭据状态"], "有效")
        arrival = store.find("arrival", 1)
        self.assertEqual(arrival["卸货时段"], "SLOT-0915-B")
        # 甲从 A 移到 B，只占 1 个时段；时段的占用总数按实际数据一致。
        occupied = {s["时段编号"]: s["占用车次"] for s in receipt["slot_occupancy"]}
        self.assertEqual(occupied["SLOT-0915-A"], 0)
        self.assertEqual(occupied["SLOT-0915-B"], 1)

    def test_specified_slot_must_match_candidate_slots(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00", "卸货时段": "SLOT-0916-A"},
        ])
        row = receipt["rows"][0]
        self.assertNotEqual(row["result"], "ok")
        self.assertEqual(row["凭据状态"], "无效")
        self.assertEqual(store.find("arrival", 1)["卸货时段"], "SLOT-0915-A")


class TestYiMissingConfirmation(unittest.TestCase):
    """乙尚未确认运输单：导入行应拒绝并指出缺哪条记录。"""

    def setUp(self):
        _reset_arrival_state()

    def test_unconfirmed_transport_reports_missing_record(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0004", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ])
        row = receipt["rows"][0]
        self.assertEqual(row["result"], "missing_transport_confirmation")
        self.assertEqual(row["凭据状态"], "无效")
        self.assertTrue(any("运输单确认记录" in item for item in row["missing_records"]))
        self.assertIsNone(row["slot_codes"] and row["slot_codes"] or None,
                          "缺少确认记录时不应占用卸货时段")
        arrival = store.find("arrival", 3)
        self.assertEqual(arrival["卸货时段"], "")
        self.assertEqual(arrival["凭据状态"], "无效")

    def test_unload_rejected_without_transport_confirmation(self):
        arrival_service.import_rows([
            {"运输单号": "TRAN-0004", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ])
        entry, message = arrival_service.run_action(3, "办理卸货")
        self.assertIsNone(entry)
        self.assertIn("运输单", message)

    def test_after_confirming_transport_reimport_original_file_occupies_slot(self):
        original = [
            {"运输单号": "TRAN-0001", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 11:00"},
            {"运输单号": "TRAN-0004", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ]
        first = arrival_service.import_rows(original, source_name="到场安排.xlsx")
        self.assertEqual(first["rows"][1]["result"], "missing_transport_confirmation")

        # 补齐乙：确认运输单后重传原表。
        transport = store.find("transport", 4)
        transport["status"] = "已确认"
        transport["pending"] = False

        second = arrival_service.import_rows(original, source_name="到场安排.xlsx")
        self.assertEqual(second["rows"][1]["result"], "ok")
        yi = store.find("arrival", 3)
        self.assertEqual(yi["卸货时段"], "SLOT-0915-A")
        self.assertEqual(yi["凭据状态"], "有效")

        # 现场同一时段车次应与实际占用一致：甲 + 乙 = 2 车，不含丙。
        slot = next(s for s in second["slot_occupancy"] if s["时段编号"] == "SLOT-0915-A")
        self.assertEqual(slot["占用车次"], 2)
        self.assertEqual(slot["有效车次"], 1)  # 甲为待确认，乙有效
        transports_in_slot = sorted(v["运输单号"] for v in slot["车辆"])
        self.assertEqual(transports_in_slot, ["TRAN-0001", "TRAN-0004"])

        board = arrival_service.board()
        board_slot = next(s for s in board["slots"] if s["时段编号"] == "SLOT-0915-A")
        self.assertEqual(board_slot["占用车次"], slot["占用车次"])


class TestRetransmitIsIdempotent(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_same_row_twice_does_not_double_book_slot(self):
        row = {"运输单号": "TRAN-0003", "布展场次": "2026秋季科技文化博览会-日场",
               "预计到场时间": "2026-09-15 09:00"}
        first = arrival_service.import_rows([row])
        self.assertEqual(first["rows"][0]["result"], "ok")
        first_slot = next(s for s in first["slot_occupancy"] if s["时段编号"] == "SLOT-0915-A")
        first_count = first_slot["占用车次"]

        second = arrival_service.import_rows([row])
        self.assertEqual(second["rows"][0]["action"], "unchanged")
        second_slot = next(s for s in second["slot_occupancy"] if s["时段编号"] == "SLOT-0915-A")
        self.assertEqual(second_slot["占用车次"], first_count)

    def test_duplicate_rows_inside_one_file_only_first_counts(self):
        row = {"运输单号": "TRAN-0003", "布展场次": "2026秋季科技文化博览会-日场",
               "预计到场时间": "2026-09-15 09:00"}
        receipt = arrival_service.import_rows([row, dict(row)])
        self.assertEqual(receipt["rows"][0]["result"], "ok")
        self.assertEqual(receipt["rows"][1]["result"], "duplicate_row")
        slot = next(s for s in receipt["slot_occupancy"] if s["时段编号"] == "SLOT-0915-A")
        # 原有甲 1 车 + 本次 1 车 = 2；重复行不再增加。
        self.assertEqual(slot["占用车次"], 2)


class TestCredentialVisibility(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_invalid_credentials_are_listed_in_receipt_and_board(self):
        board = arrival_service.board()
        invalid_numbers = [item["名额编号"] for item in board["invalid_credentials"]]
        self.assertIn("ARRV-0002", invalid_numbers)

    def test_invalid_credential_cannot_unload(self):
        entry, message = arrival_service.run_action(2, "办理卸货")
        self.assertIsNone(entry)
        self.assertIn("无效", message)

    def test_invalid_credential_does_not_occupy_slot(self):
        board = arrival_service.board()
        slot = next(s for s in board["slots"] if s["时段编号"] == "SLOT-0915-A")
        transports = [v["运输单号"] for v in slot["车辆"]]
        self.assertNotIn("TRAN-0003", transports)


class TestReceiptExport(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_receipt_csv_contains_rows_and_invalid_credentials(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0004", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ], source_name="到场安排.xlsx", operator="王运营")
        text = arrival_service.receipt_csv(receipt["batch_id"])
        self.assertIn("展品到场安排调度回执", text)
        self.assertIn("TRAN-0004", text)
        self.assertIn("无效卸货凭据", text)
        self.assertIn("卸货时段占用", text)

    def test_receipt_can_be_reopened_by_batch_id(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0004", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ])
        reopened = arrival_service.get_receipt(receipt["batch_id"])
        self.assertEqual(reopened["batch_id"], receipt["batch_id"])
        self.assertEqual(len(reopened["rows"]), 1)


class TestUnloadGateRequiresValidScheduleRegistration(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_valid_arrival_can_unload(self):
        receipt = arrival_service.import_rows([
            {"运输单号": "TRAN-0003", "布展场次": "2026秋季科技文化博览会-日场",
             "预计到场时间": "2026-09-15 09:00"},
        ])
        self.assertEqual(receipt["rows"][0]["result"], "ok")
        arrival_id = int(receipt["rows"][0]["arrival_id"])
        entry, message = arrival_service.run_action(arrival_id, "办理卸货")
        self.assertIsNotNone(entry, message)
        self.assertEqual(entry["status"], "已卸货")

    def test_schedule_must_be_confirmed(self):
        schedule = store.find("schedule", 1)
        schedule["status"] = "待确认"
        try:
            receipt = arrival_service.import_rows([
                {"运输单号": "TRAN-0003", "布展场次": "2026秋季科技文化博览会-日场",
                 "预计到场时间": "2026-09-15 09:00"},
            ])
            self.assertEqual(receipt["rows"][0]["result"], "missing_schedule_confirmation")
        finally:
            schedule["status"] = "已确认"


class TestManualCreateUsesSameRules(unittest.TestCase):
    def setUp(self):
        _reset_arrival_state()

    def test_duplicate_manual_entry_rejected(self):
        svc = service_for("arrival")
        errors = svc.validate_entry({
            "运输单号": "TRAN-0001",
            "布展场次": "2026秋季科技文化博览会-日场",
            "预计到场时间": "2026-09-15 09:00",
        })
        self.assertTrue(any("已有入场名额" in item for item in errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
