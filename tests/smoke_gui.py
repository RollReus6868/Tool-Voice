"""GUI smoke test (fake TTS provider, real ffmpeg). Run: QT_QPA_PLATFORM=offscreen python tests/smoke_gui.py [shots_dir|- W H]"""
import os, sys, shutil, tempfile, time, subprocess, traceback
from pathlib import Path
APP = Path(__file__).resolve().parents[1]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] != "-" else None
if SHOTS:
    SHOTS.mkdir(parents=True, exist_ok=True)
W, H = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (1400, 900)
tmp = Path(tempfile.mkdtemp()); os.environ["APPDATA"] = str(tmp / "appdata")
os.environ["TTS_NO_UPDATE_CHECK"] = "1"
os.environ["INWORLD_API_KEY"] = "fake"
os.environ["TTS_OMNI_FAKE"] = "1"      # OmniVoice engine = engine/omni_server.py writing tones (no torch needed)
sys.path.insert(0, str(APP)); sys.path.insert(0, str(APP / "tests"))
import ci_annotations
errors = []
def _hook(t, e, tb):
    text = "".join(traceback.format_exception(t, e, tb))
    errors.append(text); print("EXC:", text[-1500:]); ci_annotations.annotate("smoke_gui", text)
sys.excepthook = _hook

from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtCore import QTimer
import storage, main, workers, media
# never block on dialogs
for n in ("information", "warning", "critical"):
    setattr(QMessageBox, n, staticmethod(lambda *a, **k: errors.append(f"DIALOG {a[1:3]}") or QMessageBox.StandardButton.Ok))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)
QMessageBox.exec = lambda self: 0

ff = media.find_ffmpeg()
tone = tmp / "tone.mp3"
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1.5", "-c:a", "libmp3lame", str(tone)], check=True)
bg = tmp / "bg.jpg"
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720", "-frames:v", "1", str(bg)], check=True)

SYNTH_CALLS = []
class FakeProv:
    def __init__(self, fail_on=None): self.fail_on = fail_on; self.chars_used = 0
    def synthesize(self, text, vid, out, **kw):
        time.sleep(0.05)
        SYNTH_CALLS.append((text, kw))
        if "LỖI" in text: raise RuntimeError("Giả lập lỗi API")
        shutil.copyfile(tone, out); self.chars_used += len(text); return out
    def list_voices(self):
        return [
            {"voice_id": "Sarah", "name": "Sarah", "kind": "Hệ thống", "language": "en-US", "gender": "Nữ",
             "description": "Support agent", "tags": ["calm"], "source": "SYSTEM"},
            {"voice_id": "Mai", "name": "Mai", "kind": "Hệ thống", "language": "vi-VN", "gender": "Nữ",
             "description": "Giọng miền Bắc", "tags": [], "source": "SYSTEM"},
            {"voice_id": "ws__toi", "name": "Giọng clone của tôi", "kind": "Của tôi", "language": "vi-VN",
             "gender": "", "description": "", "tags": [], "source": "IVC"},
        ]
import dialogs, omni, providers
REAL_BUILD = providers.build_provider
# Inworld is faked; OmniVoice goes through the real provider and the (fake-mode) engine process
workers.build_provider = main.build_provider = dialogs.build_provider = (
    lambda name, *a, **k: REAL_BUILD(name, *a, **k) if name != "Inworld" else FakeProv())
# settings from 2.1: old default model, before the 2.2 migration; auto-sync tested explicitly below
storage.ConfigStore().save({"model_Inworld": "inworld-tts-2", "defaults_rev": 0, "inworld_auto_sync": False})

vs = storage.VoiceStore()
now = "2026-09-24T10:00:00"
vs.add({"uid": "u1", "local_name": "Giọng nam MC", "provider": "MiniMax", "provider_voice_id": "Giong_nam_MC_260924100000", "language": "Vietnamese", "created_at": now})
vs.add({"uid": "u2", "local_name": "Narrator EN", "provider": "Inworld", "provider_voice_id": "workspace__narrator_en_1727", "language": "en-US", "created_at": now})
vs.add({"uid": "u3", "local_name": "Chị Lan kể chuyện", "provider": "Inworld", "provider_voice_id": "workspace__chi_lan_1727", "language": "VI_VN", "created_at": now})

app = QApplication(sys.argv); app.setStyle("Fusion")
w = main.MainWindow(); w.resize(W, H); w.show()
def pump(n=5):
    for _ in range(n):
        app.processEvents(); time.sleep(0.02)
pump()
def wait_workers(limit=30):
    t0 = time.time()
    while any(x.isRunning() for x in list(w.workers)) and time.time() - t0 < limit: pump(2)
    pump(4)
w.open_path = lambda path: None

# ================= 3.0: MiniMax removed, OmniVoice added
assert w.stack.count() == 10 and len(main.NAV) == 10
assert [v["uid"] for v in vs.list()] == ["u2", "u3"], vs.list()            # the MiniMax voice was dropped...
assert (storage.APP_DIR / "voices_removed.json").exists()                   # ...and kept in a backup file
assert storage.ConfigStore().load()["defaults_rev"] == 3
assert "MiniMax" not in w.clone_provider.buttons and "OmniVoice" in w.clone_provider.buttons
assert not hasattr(w, "mm_key") and "OmniVoice" in w.chip_omni.text()
# clone a voice with OmniVoice (transcript left empty -> written by the engine)
sample = tmp / "mau.mp3"
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=4", "-c:a", "libmp3lame", str(sample)], check=True)
w.go(main.PAGE_CLONE); w.clone_provider.buttons["OmniVoice"].click(); pump()
assert w.clone_language.currentData() == "vi" and w.clone_language.count() > 600
assert not w.clone_ov_box.isHidden() and w.clone_denoise.isHidden()
w.clone_sample.setText(str(sample)); assert w._validate_sample(), w.clone_sample_info.text()
w.transcribe_sample(); wait_workers()
assert w.clone_ref_text.toPlainText() == "lời thoại do máy chép", w.clone_ref_text.toPlainText()
w.clone_ref_text.setPlainText(""); w.clone_name.setText("Giọng nam MC"); w.clone_instruct.setText("male, low pitch")
w.clone_consent.setChecked(True)
w.start_clone(); wait_workers()
ov = [v for v in vs.list() if v["provider"] == "OmniVoice"]
assert len(ov) == 1 and ov[0]["ref_text"] == "lời thoại do máy chép" and ov[0]["instruct"] == "male, low pitch", ov
assert ov[0]["language"] == "vi" and ov[0]["ov_kind"] == "clone"
assert omni.voice_prompt(ov[0]["provider_voice_id"]).is_file() and omni.voice_wav(ov[0]["provider_voice_id"]).is_file()
OV = ov[0]["uid"]
if SHOTS: w.grab().save(str(SHOTS / "clone_omnivoice.png"))

# excel
from openpyxl import Workbook
xl = tmp / "kich_ban.xlsx"; wb = Workbook(); ws = wb.active
ws.append(["STT", "Nội dung", "Ghi chú"])
rows = ["Xin chào các bạn, hôm nay mình sẽ hướng dẫn cách tạo giọng đọc tự động.", "Bước một: chuẩn bị file Excel với cột nội dung.",
        "LỖI giả lập dòng này", "Bước ba: bấm chạy hàng loạt và chờ kết quả.", "", "Cảm ơn các bạn đã theo dõi, hẹn gặp lại!"]
for i, r in enumerate(rows, 1): ws.append([i, r, ""])
ws.append([1, "Trùng tên file với dòng 1", ""])
wb.save(xl)
w._open_batch_file(str(xl)); pump()
assert w.batch_text_col.currentText().endswith("Nội dung"), w.batch_text_col.currentText()
assert w.batch_name_col.currentText().endswith("STT"), w.batch_name_col.currentText()
names = [t["filename"] for t in w.batch_tasks]
assert names == ["1", "2", "3", "4", "6", "1_2"], names

# bindings
w.tts_format.buttons["mp4"].click(); pump()
assert w.batch_format.value() == "mp4" and storage.ConfigStore().load()["output_format"] == "mp4"
w.tts_voice.setCurrentIndex(w.tts_voice.findData(OV)); pump()
assert w.tts_model.itemText(0) == "k2-fsa/OmniVoice" and w.tts_speed.maximum() == 1.5
assert "miễn phí" in w.tts_voice_info.text() and "male, low pitch" in w.tts_voice_info.toolTip()
w.tts_voice.setCurrentIndex(w.tts_voice.findData("u2")); pump()
assert w.tts_model.itemText(0).startswith("inworld") and w.tts_speed.maximum() == 1.5
w.clone_provider.buttons["Inworld"].click(); pump()
assert w.clone_language.currentData() == "vi-VN" and w.clone_ov_box.isHidden() and not w.clone_denoise.isHidden()
w.tts_text.setPlainText("Xin chào! " * 300); pump()
assert "2.999" in w.tts_counter.text(), w.tts_counter.text()
w._set_video_image(str(bg)); pump()

# full TTS run (fake provider) mp3+mp4
out = tmp / "out"; w.tts_output_dir.setText(str(out)); w.batch_output_dir.setText(str(out))
w.tts_format.buttons["both"].click(); w.tts_filename.setText("thu_nghiem")
w.start_tts()
t0 = time.time()
while (w.tts_worker.isRunning() or not w.tts_generate.isEnabled()) and time.time() - t0 < 60: pump(2)
pump()
assert (out / "thu_nghiem.mp3").exists() and (out / "thu_nghiem.mp4").exists(), list(out.iterdir())
assert w.tts_progress.value() == 100 and "✅" in w.tts_result.text(), w.tts_result.text()

# batch with merge
w.batch_merge.setChecked(True); w.batch_threads.setValue(3)
w.start_batch()
t0 = time.time()
while (w.batch_worker.isRunning() or not w.batch_run.isEnabled()) and time.time() - t0 < 120: pump(2)
pump()
st = w.batch_state
assert st.count("ok") == 5 and st.count("error") == 1, st
assert (out / "kich_ban_GOP.mp3").exists() and (out / "kich_ban_GOP.mp4").exists(), sorted(p.name for p in out.iterdir())
d = media.probe_duration(str(out / "kich_ban_GOP.mp4")); assert 6.5 < d < 8.5, d
assert w.batch_retry.isEnabled()
# rerun with skip -> all skipped except error row
w.batch_merge.setChecked(False)
w.start_batch()
t0 = time.time()
while (w.batch_worker.isRunning() or not w.batch_run.isEnabled()) and time.time() - t0 < 60: pump(2)
pump()
assert w.batch_state.count("skipped") == 5, w.batch_state
print("files:", sorted(p.name for p in out.iterdir()))

def shot(name, widget=None):
    pump(4)
    if SHOTS:
        (widget or w).grab().save(str(SHOTS / f"{name}.png"))

# ================= 2.2 features
# default model migrated to flash
assert storage.ConfigStore().load()["model_Inworld"] == "inworld-tts-2-flash"
w.tts_voice.setCurrentIndex(w.tts_voice.findData("u2")); pump()
assert w.tts_model.currentText() == "inworld-tts-2-flash", w.tts_model.currentText()
# Inworld-only options follow the voice / model
o = w.iw_opts["tts"]
assert not o["box"].isHidden()
assert not o["instruction"].isEnabled()
w.tts_model.setCurrentText("inworld-tts-2"); pump()
assert o["instruction"].isEnabled()
w.tts_voice.setCurrentIndex(w.tts_voice.findData(OV)); pump()
assert o["box"].isHidden() and not w.ov_boxes["tts"].isHidden()
w.tts_voice.setCurrentIndex(w.tts_voice.findData("u2")); pump()
assert w.ov_boxes["tts"].isHidden()
w.tts_model.setCurrentText("inworld-tts-2-flash"); pump()

# usage: budget + TTS run recorded
w.go(main.PAGE_SETTINGS); pump()
w.usage_plan.setCurrentIndex(w.usage_plan.findData("creator")); pump()
assert abs(w.usage_budget.value() - 25.0) < 1e-6, w.usage_budget.value()
o["delivery"].setCurrentIndex(o["delivery"].findData("CREATIVE")); o["enhance"].setChecked(True)
w.tts_text.setPlainText("Xin chào thế giới"); w.tts_format.buttons["mp3"].click(); w.tts_filename.setText("dung_thu")
SYNTH_CALLS.clear()
c_before = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"]
w.start_tts(); wait_workers()
assert SYNTH_CALLS and SYNTH_CALLS[-1][1]["options"]["delivery"] == "CREATIVE", SYNTH_CALLS[-1:]
assert SYNTH_CALLS[-1][1]["options"]["enhance"] is True
su = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])
assert su["chars"] - c_before == len("Xin chào thế giới") and su["plan"] == "creator", su
assert "%" in w.chip_usage.text() and "Inworld còn" in w.tts_usage.text(), (w.chip_usage.text(), w.tts_usage.text())
# options are shared with the batch page
assert w.iw_opts["batch"]["delivery"].currentData() == "CREATIVE"

# batch: only chosen STT rows run
w.batch_voice.setCurrentIndex(w.batch_voice.findData("u2")); pump()
assert "💵" in w.batch_status.text(), w.batch_status.text()
w.batch_rows.setText("9"); pump()
assert "vượt ngoài" in w.batch_rows_hint.text() and w._selection_error(), w.batch_rows_hint.text()
w.batch_rows.setText("2, 5-"); w._batch_load_tasks(); pump()
assert w.batch_selected == {1, 4, 5}, w.batch_selected
assert w.batch_state[0] == "unselected" and "Không chạy" in w.batch_table.item(0, main.B_STATUS).text()
assert w.tile_total.value.text() == "3/6", w.tile_total.value.text()
out2 = tmp / "out_stt"; w.batch_output_dir.setText(str(out2)); w.batch_skip.setChecked(False)
w.batch_format.buttons["mp3"].click()
before = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"]
w.start_batch()
t0 = time.time()
while (w.batch_worker.isRunning() or not w.batch_run.isEnabled()) and time.time() - t0 < 60: pump(2)
pump()
made = sorted(p.name for p in out2.iterdir())
assert made == ["1_2.mp3", "2.mp3", "6.mp3"], made
assert w.batch_state == ["unselected", "ok", "unselected", "unselected", "ok", "ok"], w.batch_state
after = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"]
exp = sum(len(w.batch_tasks[i]["text"]) for i in (1, 4, 5))
assert after - before == exp, (after - before, exp)
assert storage.ConfigStore().load()["batch_rows"] == "2, 5-"

# ================= 3.2 Hàng chờ: several Excel files, each keeping its own settings + folder
xl2 = tmp / "tap_2.xlsx"; wb = Workbook(); ws = wb.active; ws.title = "Kịch bản"
ws.append(["filename", "text"]); ws.append(["a1", "Tập hai, câu một."]); ws.append(["a2", "Tập hai, câu hai."]); wb.save(xl2)
q1, q2 = tmp / "queue_1", tmp / "queue 2"
assert not w.queue_run_btn.isEnabled() and not w.queue_del_btn.isEnabled()
# job 1: the first file, rows 2 and 5-, Inworld voice, speed 1.2, MP3
w.batch_speed.setValue(1.2); w.batch_output_dir.setText(str(q1)); pump()
w.queue_add(); pump()
# job 2: another file, another voice/model/format/folder, merged
w._open_batch_file(str(xl2)); pump(); w.batch_rows.setText("")
w.batch_voice.setCurrentIndex(w.batch_voice.findData("u3")); pump()
w.batch_model.setCurrentText("inworld-tts-2"); w.batch_speed.setValue(0.9)
w.batch_output_dir.setText(str(q2)); w.batch_format.buttons["both"].click(); w.batch_merge.setChecked(True); pump()
w.queue_add(); pump()
# job 3 then removed; moving rows keeps the jobs intact
w.queue_add(); pump(); assert w.queue_table.rowCount() == 3
w.queue_table.selectRow(2); pump(); w.queue_remove(); pump()
assert len(w.queue_jobs) == 2 and w.queue_table.rowCount() == 2 and "2 file" in w.queue_run_btn.text()
w.queue_table.selectRow(1); pump(); w.queue_move(-1); pump()
assert [Path(j["path"]).name for j in w.queue_jobs] == ["tap_2.xlsx", "kich_ban.xlsx"]
w.queue_table.selectRow(0); pump(); w.queue_move(1); pump()
assert [Path(j["path"]).name for j in w.queue_jobs] == ["kich_ban.xlsx", "tap_2.xlsx"]
j1, j2 = w.queue_jobs
assert (j1["voice"]["uid"], j1["speed"], j1["fmt"], j1["rows"], j1["indices"]) == ("u2", 1.2, "mp3", "2, 5-", [1, 4, 5]), j1
assert (j2["voice"]["uid"], j2["model"], j2["fmt"], j2["merge"], j2["out_dir"]) == ("u3", "inworld-tts-2", "both", True, str(q2))
# the form can change freely after adding: the queue keeps what was added
w.batch_output_dir.setText(str(tmp / "khong_dung")); w.batch_format.buttons["mp3"].click(); w.batch_merge.setChecked(False)
SYNTH_CALLS.clear(); errors_before = len(errors)
w.run_queue()      # checked before any event loop turn: a fast machine may finish the 3 fake rows at once
assert w.queue_jobs[0]["status"] == "running" and not w.queue_add_btn.isEnabled() and not w.batch_run.isEnabled()
t0 = time.time()
while (w.queue_pos is not None or (w.batch_worker and w.batch_worker.isRunning())) and time.time() - t0 < 120: pump(2)
pump()
assert [j["status"] for j in w.queue_jobs] == ["done", "done"], [(j["status"], j.get("message")) for j in w.queue_jobs]
assert sorted(p.name for p in q1.iterdir()) == ["1_2.mp3", "2.mp3", "6.mp3"], sorted(p.name for p in q1.iterdir())
made2 = sorted(p.name for p in q2.iterdir())
assert made2 == ["a1.mp3", "a1.mp4", "a2.mp3", "a2.mp4", "tap_2_GOP.mp3", "tap_2_GOP.mp4"], made2
assert not (tmp / "khong_dung").exists()
speeds = {round(kw["speed"], 2) for _t, kw in SYNTH_CALLS}
models = {kw["model"] for _t, kw in SYNTH_CALLS}
assert speeds == {1.2, 0.9} and models == {"inworld-tts-2-flash", "inworld-tts-2"}, (speeds, models)
assert "✅ 3" in w.queue_table.item(0, 6).text() and "✅ 2" in w.queue_table.item(1, 6).text()
assert "Hàng chờ hoàn tất" in w.batch_status.text() and "2/2 file" in w.batch_status.text(), w.batch_status.text()
assert len(errors) == errors_before, errors[errors_before:]
assert w.batch_run.isEnabled() and w.queue_run_btn.isEnabled() and not w.batch_retry.isEnabled()
shot("batch_queue")
# stop: the running file stops and the next one never starts
w.run_queue(); w.stop_batch()      # stop at once, before the first file can finish
t0 = time.time()
while (w.queue_pos is not None or (w.batch_worker and w.batch_worker.isRunning())) and time.time() - t0 < 60: pump(2)
pump()
assert w.queue_jobs[1]["status"] == "stopped" and "dừng" in w.batch_status.text(), (w.queue_jobs, w.batch_status.text())
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
w.queue_clear(); pump()
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)
assert not w.queue_jobs and w.queue_table.rowCount() == 0 and not w.queue_run_btn.isEnabled()
w._open_batch_file(str(xl)); w.batch_format.buttons["mp3"].click(); w.batch_merge.setChecked(False); pump()

# voice browser dialog
dlg = dialogs.ImportVoicesDialog("Inworld", {}, {}, {"Sarah"}, w, kind="Tất cả", preview=lambda v: w._preview_voice(
    "Inworld", v["voice_id"], v["name"], v.get("language", ""), "pv_" + v["voice_id"]))
dlg.resize(1100, 560); dlg.show()
t0 = time.time()
while not dlg.voices and time.time() - t0 < 10: pump(2)
pump()
assert dlg.table.rowCount() == 2, dlg.table.rowCount()   # auto-filtered to vi-VN
assert dlg.lang.currentData() == "vi-VN"
dlg.lang.setCurrentIndex(0); pump()
assert dlg.table.rowCount() == 3
assert dlg.table.item(0, 0).text().startswith("Giọng clone")    # own voices first
dlg.search.setText("support"); pump()
assert dlg.table.rowCount() == 1 and "đã có" in dlg.table.item(0, 0).text()
dlg.search.setText(""); dlg.gender.setCurrentIndex(dlg.gender.findData("Nữ")); pump()
assert dlg.table.rowCount() == 2
shot("dialog_voices", dlg)
dlg.table.selectRow(1); pump()
assert dlg.use_btn.isEnabled() and dlg.preview_btn.isEnabled()
chars0 = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"]
dlg._preview(); wait_workers()
assert main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"] > chars0
chosen = dlg.selected()[0]
dlg._use_now(); pump()
assert dlg.use_now == chosen and dlg.result() == 1
w._add_voice("Inworld", chosen["voice_id"], chosen["name"], chosen["language"]); w.refresh_voices()
w.use_voice_id("Inworld", chosen["voice_id"]); pump()
assert w._voice_from_combo(w.tts_voice)["provider_voice_id"] == chosen["voice_id"]

# sync adds only the user's own voices
n0 = len(w.voice_store.list())
w.sync_inworld_voices(silent=True); wait_workers()
names = [v["local_name"] for v in w.voice_store.list()]
assert len(names) == n0 + 1 and "Giọng clone của tôi" in names and "Mai" not in names, names
w.sync_inworld_voices(silent=True); wait_workers()
assert len(w.voice_store.list()) == n0 + 1
# usage page: sync with the numbers from Inworld's Billing / Usage pages
w.go(main.PAGE_USAGE); pump()
sd = dialogs.SyncUsageDialog(w._usage_data(), w)
sd.balance.setText("$24.97"); sd.total.setText("2,755 characters")
sd.model_edits["inworld-tts-2-flash"].setText("2.5K"); sd.model_edits["inworld-tts-2"].setText("270"); pump()
assert sd.ok_btn.isEnabled() and "2.485" in sd.preview.text(), sd.preview.text()
shot("dialog_sync", sd)
bal, chars, days = sd._parse()
assert (bal, chars, days) == (24.97, {"inworld-tts-2-flash": 2485, "inworld-tts-2": 270}, 30), (bal, chars, days)
sd.total.setText("abc"); pump()
assert not sd.ok_btn.isEnabled() and "⚠" in sd.preview.text()
sd.close()
w.apply_usage_sync(bal, chars, days); pump()
d = w._usage_data()
se = main.usage.series(d, "30d")
assert se["sync_included"] and se["totals"]["inworld-tts-2"]["chars"] >= 270, se["totals"]
assert w.usage_view.value() == "30d"
assert w.usage_table.rowCount() == len(se["models"]) + 1
assert w.usage_table.item(w.usage_table.rowCount() - 1, 1).text() == main.usage.fmt_int(se["chars"])
assert "đồng bộ" in w.usage_legend.text() and "vừa xong" in w.u_tile_sync.value.text()
su = main.usage.summary(d)
assert su["source"] == "sync" and 0 < su["remaining"] <= 24.97, su
w.usage_view.set_value("24h", emit=True); pump()
assert "30 ngày" in w.usage_note.text(), w.usage_note.text()
w.usage_group.set_value("total", emit=True); pump()
assert w.usage_table.rowCount() == 1
w.usage_group.set_value("model", emit=True); w.usage_view.set_value("30d", emit=True); pump()
# chip opens the usage page
w.go(main.PAGE_TTS); w.chip_usage.mousePressEvent(None); pump()
assert w.stack.currentIndex() == main.PAGE_USAGE
# the 100 % credit only drives "remaining" until a balance is synced
w.usage_budget.setValue(25.0); w._usage_settings_changed()
before = main.usage.summary(w._usage_data())["remaining"]
w._record_usage("Inworld", "inworld-tts-2-flash", 1_000_000)   # $10 on Creator
after = main.usage.summary(w._usage_data())["remaining"]
assert abs((before - after) - 10.0) < 1e-6, (before, after)
assert "%" in w.chip_usage.text(), w.chip_usage.text()

# ================= 3.0: OmniVoice end to end (fake engine) =================
w.go(main.PAGE_OMNI); pump()
assert "Đã cài" in w.omni_status.text() and w.omni_load_btn.isEnabled(), w.omni_status.text()
# generation settings are saved as soon as they change and travel with every request
w.ov_fields["num_step"].setValue(16); w.ov_fields["denoise"].setChecked(False); w.ov_fields["normalize_text"].setChecked(True); pump()
cfg = storage.ConfigStore().load()
assert (cfg["ov_num_step"], cfg["ov_denoise"], cfg["ov_normalize_text"]) == (16, False, True), cfg
REQS = []
_real_request = omni.ENGINE.request
def _spy(req, **kw):
    REQS.append(dict(req)); return _real_request(req, **kw)
omni.ENGINE.request = _spy
# read text with the cloned OmniVoice voice: free, so the Inworld usage must not move
w.go(main.PAGE_TTS); w.tts_voice.setCurrentIndex(w.tts_voice.findData(OV)); pump()
assert "miễn phí" in w.tts_usage.text() and not w.tts_usage.isHidden(), w.tts_usage.text()
tags = w.ov_boxes["tts"].findChild(main.QComboBox)
w.tts_text.setPlainText(""); tags.setCurrentIndex(1); tags.activated.emit(1); pump()
assert w.tts_text.toPlainText() == "[laughter] " and tags.currentIndex() == 0, w.tts_text.toPlainText()
w.tts_text.setPlainText("[laughter] Xin chào từ OmniVoice. " * 24)       # 800+ chars -> 2 requests
assert "2 đoạn" in w.tts_counter.text() and "💵" not in w.tts_counter.text(), w.tts_counter.text()
w.tts_speed.setValue(1.2); w.tts_format.buttons["both"].click(); w.tts_filename.setText("omni_doc")
u0 = main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"]
w.start_tts(); wait_workers(60)
assert (out / "omni_doc.mp3").exists() and (out / "omni_doc.mp4").exists(), w.tts_result.text()
tts = [r for r in REQS if r["cmd"] == "tts"]
assert len(tts) == 2 and tts[0]["prompt"].endswith(ov[0]["provider_voice_id"] + ".pt"), tts
assert tts[0]["instruct"] == "male, low pitch" and tts[0]["speed"] == 1.2 and tts[0]["language"] == "vi", tts[0]
assert tts[0]["config"]["num_step"] == 16 and tts[0]["config"]["denoise"] is False and tts[0]["normalize_text"] is True
assert main.usage.summary(storage.ConfigStore().load()["inworld_usage"])["chars"] == u0
# fixed duration: one request for the whole text, speed ignored
w.ov_fields["duration"].setValue(2.0); pump(); REQS.clear()
w.tts_filename.setText("omni_2s"); w.tts_format.buttons["mp3"].click(); w.start_tts(); wait_workers(60)
tts = [r for r in REQS if r["cmd"] == "tts"]
assert len(tts) == 1 and tts[0]["duration"] == 2.0 and "speed" not in tts[0], tts
assert 1.7 < media.probe_duration(str(out / "omni_2s.mp3")) < 2.4
w.ov_fields["duration"].setValue(0.0); pump()
# 3.1 Khoảng nghỉ giữa câu: one request per piece, the chosen silence after each mark inside the text
w.ov_fields["pause_enabled"].setChecked(True); w.ov_fields["pause_period"].setValue(0.8); pump()
cfg = omni.gen_options(storage.ConfigStore().load())
assert (cfg["pause_enabled"], cfg["pause_period"], cfg["pause_comma"]) == (True, 0.8, 0.25), cfg
w.tts_text.setPlainText("Gold. pearls, silk."); w.tts_speed.setValue(1.0); w.tts_filename.setText("omni_pause"); REQS.clear()
w.start_tts(); wait_workers(60)
tts = [r for r in REQS if r["cmd"] == "tts"]
assert [r["text"] for r in tts] == ["Gold.", "pearls,", "silk."] and tts[0]["config"]["pad_duration"] == 0.0, tts
# fake engine: 0.4 s per piece + 0.8 after "." + 0.25 after "," + 0.1 padding at each end
assert abs(media.probe_duration(str(out / "omni_pause.mp3")) - (1.2 + 0.8 + 0.25 + 0.2)) < 0.1
w.ov_fields["pause_enabled"].setChecked(False); pump()
# voice design: preview, then keep exactly that voice
w.go(main.PAGE_OMNI); pump(); REQS.clear()
w.design_combos[0].setCurrentIndex(w.design_combos[0].findData("female"))
w.design_combos[2].setCurrentIndex(w.design_combos[2].findData("high pitch"))
assert w._design_instruct() == "female, high pitch"
assert not w.design_save_btn.isEnabled()
w.design_preview(); wait_workers(60)
assert w.design_last and Path(w.design_last["wav"]).is_file() and w.design_save_btn.isEnabled(), w.design_status.text()
assert REQS[-1]["instruct"] == "female, high pitch" and REQS[-1]["prompt"] is None and REQS[-1]["language"] == "vi", REQS[-1]
w.design_name.setText("Nữ trẻ giọng cao"); w.design_save(); wait_workers(60)
des = [v for v in vs.list() if v.get("ov_kind") == "design"]
assert len(des) == 1 and des[0]["instruct"] == "female, high pitch" and des[0]["ref_text"] == main.DESIGN_TEXT["vi"], des
assert REQS[-1]["cmd"] == "prompt" and REQS[-1]["ref_text"] == main.DESIGN_TEXT["vi"]
assert w._voice_from_combo(w.tts_voice)["uid"] == des[0]["uid"]            # selected for reading right away
for c in w.design_combos: c.setCurrentIndex(0)
assert w._design_instruct() == ""                                           # all "Tự động" = Auto Voice
shot("omni_page")
# batch with the designed voice: the "LỖI" row fails inside the engine, the others are written
w.go(main.PAGE_BATCH); w.batch_voice.setCurrentIndex(w.batch_voice.findData(des[0]["uid"])); pump()
assert not w.ov_boxes["batch"].isHidden() and w.iw_opts["batch"]["box"].isHidden()
w.batch_rows.setText(""); w._batch_load_tasks(); pump()
assert "💵" not in w.batch_status.text(), w.batch_status.text()
out3 = tmp / "out_omni"; w.batch_output_dir.setText(str(out3)); w.batch_threads.setValue(3); w.batch_merge.setChecked(True)
w.start_batch()
t0 = time.time()
while (w.batch_worker.isRunning() or not w.batch_run.isEnabled()) and time.time() - t0 < 120: pump(2)
pump()
assert w.batch_state.count("ok") == 5 and w.batch_state.count("error") == 1, w.batch_state
assert "Giả lập lỗi" in w.batch_table.item(2, main.B_STATUS).text(), w.batch_table.item(2, main.B_STATUS).text()
assert (out3 / "kich_ban_GOP.mp3").exists(), sorted(p.name for p in out3.iterdir())
w.batch_merge.setChecked(False); w.batch_rows.setText("2, 5-")
# preview + delete: an OmniVoice voice lives only on this computer, so deleting removes its files
w._preview_voice("OmniVoice", des[0]["provider_voice_id"], des[0]["local_name"], "vi", "pv_omni"); wait_workers(60)
assert (storage.APP_DIR / "preview" / "pv_omni.mp3").exists()
w.go(main.PAGE_CLONE); w.voice_table.selectRow(w.voice_table.rowCount() - 1); pump()
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
w.remove_selected_voice(); pump()
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)
assert not [v for v in vs.list() if v.get("ov_kind") == "design"]
assert not omni.voice_prompt(des[0]["provider_voice_id"]).exists()
# engine controls
assert omni.ENGINE.running()
w.omni_load(); wait_workers(30); assert omni.ENGINE.device == "giả lập" and "giả lập" in w.omni_status.text()
w.omni_stop(); pump(); assert not omni.ENGINE.running() and not w.omni_stop_btn.isEnabled()
omni.ENGINE.request = _real_request
# not installed: nothing is sent, the user is taken to the OmniVoice page (the warning box counts as 1 dialog)
n_err = len(errors)
os.environ.pop("TTS_OMNI_FAKE"); w._refresh_omni(); pump()
# (a Mac with an Intel chip cannot run OmniVoice at all: the page says so instead of offering the install)
expect = "không chạy được" if omni.unsupported_reason() else "Chưa cài"
assert expect in w.omni_status.text() and "⚪" in w.chip_omni.text() and not w.omni_load_btn.isEnabled(), w.omni_status.text()
assert w.omni_install_btn.isEnabled() == (not omni.unsupported_reason())
assert "Cài đặt bộ máy" in w.omni_install_btn.text()
w.go(main.PAGE_TTS); w.tts_voice.setCurrentIndex(w.tts_voice.findData(OV)); pump()
assert not w._provider_ready("OmniVoice") and w.stack.currentIndex() == main.PAGE_OMNI
assert len(errors) == n_err + 1 and "Chưa cài OmniVoice" in errors[-1], errors[n_err:]
del errors[n_err:]
os.environ["TTS_OMNI_FAKE"] = "1"; w._refresh_omni(); pump()
w.ov_fields["num_step"].setValue(8); w.ov_fields["pause_comma"].setValue(1.0); w._ov_reset(); pump()
assert w.ov_fields["num_step"].value() == 32 and w.ov_fields["denoise"].isChecked() and not w.ov_fields["normalize_text"].isChecked()
assert w.ov_fields["pause_comma"].value() == 1.0                      # each card resets only its own settings
w._ov_reset(pause=True); pump()
assert w.ov_fields["pause_comma"].value() == 0.25 and w.ov_fields["pause_period"].value() == 0.5

# ================= 3.4: dictionary, pauses, checks, loudness, voice column, VoxCPM2, smooth big tables
def run_batch_and_wait(limit=120):
    t0 = time.time()
    while (w.batch_worker.isRunning() or not w.batch_run.isEnabled()) and time.time() - t0 < limit: pump(2)
    pump()
# dictionary dialog: add, reload, trial line, import, delete; the button shows how many entries are on
dlg = dialogs.PronunciationDialog([], vs.list(), w, language="en-US", voice_id="x", speak=lambda *a: None); dlg.show(); pump()
dlg.term.setText("Nebuchadnezzar"); dlg.say.setText("neb-uh-kuhd-NEZ-er"); dlg._store()
dlg._store(); assert "từ gốc" in dlg.err.text(), dlg.err.text()
dlg.term.setText("read"); dlg.say.setText("red"); dlg.before.setText("have, has"); dlg.lang.setCurrentIndex(dlg.lang.findData("en")); dlg._store()
assert len(dlg.entries) == 2 and dlg.table.rowCount() == 2 and dlg.current is None
dlg.trial.setText("Nebuchadnezzar and I have read it."); pump()
assert "neb-uh-kuhd-NEZ-er and I have red it." in dlg.result.text(), dlg.result.text()
dlg.table.selectRow(0); pump(); assert dlg.term.text() == "Nebuchadnezzar" and "Cập nhật" in dlg.save_btn.text()
dlg.say.setText("neb-uh-kuhd-NEZZ-er"); dlg._store(); assert dlg.entries[0]["say"] == "neb-uh-kuhd-NEZZ-er" and len(dlg.entries) == 2
shot("dialog_dictionary", dlg)
import speech
speech.export_file(str(tmp / "tu_dien.xlsx"), [{"term": "Elisha", "say": "ee-LIE-shuh"}, {"term": "read", "say": "RED", "lang": "en", "before": "have, has"}])
dlg.load_file(str(tmp / "tu_dien.xlsx")); assert len(dlg.entries) == 3 and "Thêm 1 mục, cập nhật 1" in dlg.err.text(), dlg.err.text()
dlg.search.setText("elis"); pump(); assert dlg.table.rowCount() == 1
dlg.table.selectRow(0); pump(); dlg._delete(); assert len(dlg.entries) == 2
dlg.search.setText(""); dlg.table.item(1, 0).setCheckState(main.Qt.CheckState.Unchecked); assert dlg.entries[1]["on"] is False
dlg.term.setText("Bước"); dlg.say.setText("Buốc"); dlg._finish()              # typed but not added: kept
assert len(dlg.entries) == 3 and dlg.entries[-1]["term"] == "Bước", dlg.entries
w.set_dictionary(dlg.entries); assert "(2)" in w.dict_buttons[0].text() and len(storage.load_pronunciation()) == 3
# one look at the page: a voice column, a speed column, [pause] and the dictionary, two providers in one file
w.voice_store.add({"uid": "vx", "local_name": "Vox kể chuyện", "provider": "VoxCPM2", "provider_voice_id": "vx_test", "language": "es", "ref_text": "hola", "created_at": now})
shutil.copyfile(omni.voice_wav(ov[0]["provider_voice_id"]), omni.voice_wav("vx_test")); w.refresh_voices()
xl4 = tmp / "nhieu_giong.xlsx"
def write4(third="Dòng ba do giọng Vox đọc."):
    wb = Workbook(); ws = wb.active; ws.append(["filename", "text", "Giọng", "Tốc độ"])
    ws.append(["n1", "Dòng một [pause 1s] có nghỉ.", "", ""]); ws.append(["n2", "Bước hai đọc nhanh hơn.", "Giọng nam MC", "1.2"])
    ws.append(["n3", third, "vox KỂ chuyện", ""]); wb.save(xl4)
write4()
w.go(main.PAGE_BATCH); w.batch_voice.setCurrentIndex(w.batch_voice.findData(OV)); w._open_batch_file(str(xl4)); w.batch_rows.setText(""); pump()
assert w.batch_voice_col.currentText().endswith("Giọng") and w.batch_speed_col.currentText().endswith("Tốc độ")
assert not w.batch_table.isColumnHidden(main.B_VOICE) and w.batch_table.item(2, main.B_VOICE).text() == "vox KỂ chuyện"
out4 = tmp / "out_34"; w.batch_output_dir.setText(str(out4)); w.batch_skip.setChecked(True); w.batch_format.buttons["mp3"].click()
w.batch_loudness.setCurrentIndex(w.batch_loudness.findData("-16")); pump()
assert w.tts_loudness.currentData() == "-16" and storage.ConfigStore().load()["loudness"] == "-16"
REQS.clear(); omni.ENGINE.request = _spy; w.batch_threads.setValue(1)
w.start_batch(); run_batch_and_wait()
assert w.batch_state == ["ok"] * 3, (w.batch_state, w.batch_detail)
sent = [r for r in REQS if r["cmd"] in ("tts", "vox_tts")]
assert [r["text"] for r in sent if r["cmd"] == "tts"][:2] == ["Dòng một", "có nghỉ."] and all(r["seed"] > 0 for r in sent), sent
assert next(r for r in sent if "hai" in r["text"])["speed"] == 1.2 and "Buốc hai" in " ".join(r["text"] for r in sent)
vx = next(r for r in sent if r["cmd"] == "vox_tts"); assert vx["audio"].endswith("vx_test.wav") and vx["ref_text"] == "hola"
assert abs(main.quality.measure(str(out4 / "n1.mp3"))[0] + 16) < 1.2
# again: everything is skipped; one corrected row in Excel: only that row is read
w.start_batch(); run_batch_and_wait(); assert w.batch_state == ["skipped"] * 3, w.batch_state
time.sleep(0.05); write4("Dòng ba đã được sửa lại."); REQS.clear()
w.start_batch(); run_batch_and_wait(); assert w.batch_state == ["skipped", "skipped", "ok"], w.batch_state
assert [r["text"] for r in REQS if r["cmd"] == "vox_tts"] == ["Dòng ba đã được sửa lại."], REQS
# read chosen rows again with another seed; notes select the rows worth listening to
w.batch_table.selectRow(0); pump(); assert w.batch_again.isEnabled() and w._row_file(0).endswith("n1.mp3")
REQS.clear(); w.reread_selected(); run_batch_and_wait()
assert w.batch_state == ["ok", "skipped", "ok"] and all(r["text"] in ("Dòng một", "có nghỉ.") for r in REQS if r["cmd"] == "tts"), (w.batch_state, REQS)
w.batch_map = [0, 1, 2]; w._batch_row_note(2, ["đọc thêm “ten de” ở đầu"]); w._batch_row_note(0, ["im lặng 2.1s ở 0:01.0"]); pump()
assert "Nghe lại" in w.batch_table.item(2, main.B_STATUS).text() and "(2)" in w.batch_pick_notes.text()
w.select_noted(); assert w._picked_rows() == [0, 2]
shot("batch_34")
# a voice name that is not in the library stops the run before anything is read, and says which row
w.voice_store.remove("vx"); w.refresh_voices(); n_err = len(errors); REQS.clear()
w.start_batch(); pump()
assert len(errors) == n_err + 1 and "vox KỂ chuyện" in errors[-1] and "dòng Excel 4" in errors[-1] and not REQS, errors[n_err:]
del errors[n_err:]
w.batch_voice_col.setCurrentIndex(0); w.batch_speed_col.setCurrentIndex(0); pump()
assert w.batch_table.isColumnHidden(main.B_VOICE)
w.batch_loudness.setCurrentIndex(0); w.set_dictionary([]); assert w.dict_buttons[0].text() == "📖 Từ điển phát âm"
# VoxCPM2 page: settings, a voice from a description, clone, read
w.go(main.PAGE_VOX); pump(); assert "Đã cài" in w.vox_status.text(), w.vox_status.text()
w.vx_fields["num_step"].setValue(20); w.vx_fields["seed"].setValue(77); pump()
assert storage.ConfigStore().load()["vx_num_step"] == 20
w.vox_lang.setCurrentIndex(w.vox_lang.findData("es")); pump(); assert w.vox_text.toPlainText() == main.DESIGN_TEXT["es"]
w.vox_desc.setPlainText("A warm old man"); REQS.clear(); w.vox_design(); wait_workers(60)
assert REQS[-1]["cmd"] == "vox_tts" and REQS[-1]["instruct"] == "A warm old man" and REQS[-1]["audio"] is None and w.vox_save_btn.isEnabled()
w.vox_name.setText("Ông kể chuyện"); w.vox_save(); wait_workers(60)
vv = [v for v in vs.list() if v["provider"] == "VoxCPM2"]
assert len(vv) == 1 and vv[0]["ref_text"] == main.DESIGN_TEXT["es"] and vv[0]["instruct"] == "" and vv[0]["design"] == "A warm old man", vv
w.go(main.PAGE_TTS); assert w._voice_from_combo(w.tts_voice)["uid"] == vv[0]["uid"] and w.tts_model.currentText() == "openbmb/VoxCPM2"
assert not w.ov_boxes["tts"].isHidden() and w.ov_boxes["tts"].tags.isHidden() and "thương mại" in w.ov_boxes["tts"].note.text()
w.tts_text.setPlainText(""); w._insert_text("[pause 1s] "); assert w.tts_text.toPlainText() == "[pause 1s] "
w.tts_text.setPlainText("Hola a todos. [pause 0.5s] Adiós."); w.tts_filename.setText("vox_doc"); REQS.clear(); w.start_tts(); wait_workers(60)
sent = [r for r in REQS if r["cmd"] == "vox_tts"]
assert len(sent) == 2 and sent[0]["seed"] == 77 and sent[0]["num_step"] == 20 and (out / "vox_doc.mp3").exists(), (sent, w.tts_result.text())
w.go(main.PAGE_CLONE); w.clone_provider.buttons["VoxCPM2"].click(); pump()
assert not w.clone_ov_box.isHidden() and "chất giọng" in w.clone_ref_text.placeholderText() and w.clone_language.findData("es") >= 0
w.clone_name.setText("Vox clone"); w.clone_instruct.setText("calm, slow storytelling"); w.clone_ref_text.setPlainText(""); w.start_clone(); wait_workers(60)
vv = [v for v in vs.list() if v["local_name"] == "Vox clone"]; assert vv and vv[0]["instruct"] == "calm, slow storytelling", vs.list()
assert omni.voice_wav(vv[0]["provider_voice_id"]).is_file()
if SHOTS: w.grab().save(str(SHOTS / "clone_vox.png"))
w.go(main.PAGE_VOX); w.vx_fields["pause_enabled"].setChecked(True); w.vx_fields["pause_period"].setValue(0.9); pump()
cfg = storage.ConfigStore().load(); assert cfg["vx_pause_enabled"] is True and cfg["vx_pause_period"] == 0.9 and not cfg.get("ov_pause_enabled")
omni.ENGINE.request = _spy; REQS.clear(); w.go(main.PAGE_TTS); w.tts_voice.setCurrentIndex(w.tts_voice.findData(vv[0]["uid"])); pump()
w.tts_text.setPlainText("Uno. Dos."); w.tts_filename.setText("vox_pausa"); w.start_tts(); wait_workers(60)
assert [r["text"] for r in REQS if r["cmd"] == "vox_tts"] == ["Uno.", "Dos."], REQS
omni.ENGINE.request = _real_request
w._vx_reset(); assert w.vx_fields["num_step"].value() == 10 and w.vx_fields["seed"].value() == 0
assert w.vx_fields["pause_period"].value() == 0.9                      # each card resets only its own settings
w._vx_reset(pause=True); assert not w.vx_fields["pause_enabled"].isChecked() and w.vx_fields["pause_period"].value() == 0.5
omni.ENGINE.request = _real_request
# smooth: a 3,000-row file with equal names must never freeze the window again (3.3 needed 80 s for one column change)
xlb = tmp / "lon.xlsx"; wb = Workbook(); ws = wb.active; ws.append(["filename", "text", "nhom"])
for i in range(3000): ws.append([f"{i + 1:04d}", "In the beginning God created the heaven and the earth. " * 3, "x"])
wb.save(xlb); w.go(main.PAGE_BATCH); w._open_batch_file(str(xlb)); pump()
def took(fn):
    t0 = time.perf_counter(); fn(); app.processEvents(); return time.perf_counter() - t0
slow = {"cột": took(lambda: w.batch_name_col.setCurrentIndex(3)), "tải lại": took(w._batch_load_tasks), "STT": took(lambda: w.batch_rows.setText("1-50"))}
print("3,000 rows, seconds:", {k: round(v, 2) for k, v in slow.items()})
assert max(slow.values()) < 5, slow
assert w.batch_tasks[2999]["filename"] == "x_3000" and w.tile_total.value.text() == "50/3000"
w.batch_rows.setText(""); w._open_batch_file(str(xl)); pump()

# ================= 3.0: two looks (classic / Youwee), both modes, every page
w.tts_voice.setCurrentIndex(w.tts_voice.findData("u2")); pump()
w.tts_format.buttons["mp3"].click()
PAGES = ["clone", "tts", "batch", "video", "omni", "vox", "settings", "usage", "update", "guide"]
overflow = []
checked = {}
def widest(root, n=6):
    """The widgets that force a page wider than the window: biggest minimum widths first."""
    from PyQt6.QtWidgets import QWidget
    rows = []
    for c in root.findChildren(QWidget):
        if c.isVisibleTo(root):
            mw = max(c.minimumSizeHint().width(), c.minimumWidth())
            text = getattr(c, "text", lambda: "")() if hasattr(c, "text") else ""
            rows.append((mw, f"{type(c).__name__}[{c.objectName() or str(text)[:28]}]={mw}"))
    return ", ".join(t for _mw, t in sorted(rows, reverse=True)[:n])
assert w.ui_style.value() == "classic" and not w.ui_theme.isEnabled()
for style in ("classic", "youwee"):
    w.ui_style.set_value(style, emit=True); pump()
    assert storage.ConfigStore().load()["ui_style"] == style
    for mode in ("dark", "light"):
        w.apply_theme(mode); pump()
        for i, n in enumerate(PAGES):
            w.go(i)
            if n == "video": w._update_video_preview()
            pump(3)       # a page is laid out again only once it is shown: without this the scrollbar is stale
            sa = w.stack.widget(i).findChild(main.QScrollArea)
            fm = w.status_label.fontMetrics()                  # the font this style really got
            real_fonts = fm.horizontalAdvance("i" * 20) < 0.7 * fm.horizontalAdvance("M" * 20)
            checked[style] = real_fonts
            if sa.horizontalScrollBar().maximum() and real_fonts:
                overflow.append(f"{style}/{mode}/{n}: +{sa.horizontalScrollBar().maximum()}px, viewport "
                                f"{sa.viewport().width()} | widest: {widest(sa.widget())}")
            shot(f"{style}_{mode}_{i}_{n}")
# The width check needs real text metrics. Qt's "offscreen" platform on Windows has no system fonts:
# without one, every character is a same-width box about twice as wide as real text and every page
# "overflows". So a style is only checked where its font has "i" narrower than "M" - everywhere on
# Linux/macOS, and for the Youwee style (which brings its own Nunito font) on Windows too.
print("page width check per style (False = skipped, no proportional font here):", checked)
assert checked.get("youwee"), checked
if overflow:      # a page that needs a horizontal scrollbar at this window size is a layout bug
    from PyQt6.QtGui import QFontInfo
    fi, fm = QFontInfo(w.status_label.font()), w.status_label.fontMetrics()
    raise AssertionError(" || ".join(overflow[:3]) + f" || {len(overflow)} page(s) wider than the {W}x{H} window; "
                         f"font {fi.family()} {fi.pixelSize()}px, i/M {fm.horizontalAdvance('i' * 20)}/{fm.horizontalAdvance('M' * 20)}, "
                         f"{w.logicalDpiX()} dpi, stack {w.stack.width()}px")
assert w.ui_theme.isEnabled() and "Nunito" in app.styleSheet()
w.ui_theme.set_value("sunset", emit=True); pump()
assert storage.ConfigStore().load()["ui_theme"] == "sunset" and main.youwee_colors("light", "sunset")["primary"] in app.styleSheet()
shot("youwee_sunset_settings", None) if not w.go(main.PAGE_SETTINGS) else None
w.ui_style.set_value("classic", emit=True); pump()
assert "Nunito" not in app.styleSheet()
w.close(); pump()
assert not omni.ENGINE.running()
print("errors:", len(errors))
for e in errors: print(e[:600]); ci_annotations.annotate("smoke_gui", e)
sys.exit(1 if errors else 0)
