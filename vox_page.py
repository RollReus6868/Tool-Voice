"""The 💎 VoxCPM2 page (3.4), mixed into MainWindow. Same engine process and environment as OmniVoice (omni.py)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox,
                             QProgressBar, QSpinBox, QTextEdit, QVBoxLayout, QWidget)

import omni
import speech
from providers import LANGUAGES, LICENSE_NOTE, build_provider
from storage import APP_DIR
from theme import STATUS_COLORS
from utils import DESIGN_TEXT
from widgets import Card, ResponsiveRow, button, label

VOX_URL = "https://github.com/OpenBMB/VoxCPM"
DESCRIPTIONS = [
    ("Nam trung niên, trầm, điềm tĩnh (người dẫn chuyện)",
     "A middle-aged man with a deep, calm and authoritative narrator voice"),
    ("Nam, trầm ấm, kể chuyện chậm rãi", "A man with a rich warm baritone voice, slow and heartfelt storytelling"),
    ("Ông lớn tuổi, khàn, từng trải", "An elderly man with a husky, wise voice, telling a story by the fire"),
    ("Nữ trẻ, ấm áp, dịu dàng", "A young woman with a warm, gentle and sweet voice"),
    ("Nữ trưởng thành, rõ ràng, chuyên nghiệp", "A mature woman with a clear, confident, professional voice"),
    ("Nam trẻ, năng động", "An energetic young man with a bright, friendly voice, speaking a little fast"),
]


class VoxPageMixin:
    def _page_vox(self):
        page, lay, head = self._page(
            "💎", "VoxCPM2 — miễn phí, dùng thương mại được",
            "Model mã nguồn mở của OpenBMB: âm thanh 48 kHz, 30 ngôn ngữ (có Anh, Tây Ban Nha, Việt), clone giọng và "
            "tạo giọng bằng lời mô tả. Dùng chung bộ máy với OmniVoice.", "cyan")
        head.addWidget(button("🔗 Dự án VoxCPM", tint="blue", slot=lambda: QDesktopServices.openUrl(QUrl(VOX_URL))))
        row = ResponsiveRow(1000)
        self.responsive.append(row)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)

        eng = Card("🧩  Bộ máy", "cyan")
        self.vox_status = label("", role="cardTitle")
        self.vox_status.setWordWrap(True)
        eng.add(self.vox_status)
        self.vox_detail = label("", role="hint", wrap=True)
        self.vox_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        eng.add(self.vox_detail)
        self.vox_install_btn = button("⬇   Cài đặt VoxCPM2", variant="blue", size="big", slot=self.vox_install)
        eng.add(self.vox_install_btn)
        self.vox_progress = QProgressBar()
        self.vox_progress.hide()
        eng.add(self.vox_progress)
        er = QHBoxLayout()
        self.vox_load_btn = button("🔥 Nạp model", tint="green", slot=self.vox_load,
                                   tip="Nạp model sẵn vào bộ nhớ (lần đầu tải khoảng 5 GB) để lần đọc đầu không phải chờ")
        self.vox_stop_btn = button("⏹ Tắt bộ máy", tint="amber", slot=self.omni_stop,
                                   tip="Giải phóng RAM/VRAM. Bộ máy tự bật lại khi cần")
        self.vox_remove_btn = button("🗑 Gỡ", tint="red", slot=self.vox_uninstall,
                                     tip="Xóa VoxCPM2 và model của nó. OmniVoice và các giọng đã lưu được giữ lại")
        er.addWidget(self.vox_load_btn)
        er.addWidget(self.vox_stop_btn)
        er.addStretch()
        er.addWidget(self.vox_remove_btn)
        eng.add(er)
        eng.add(label("📜 " + LICENSE_NOTE["VoxCPM2"] + " Vẫn cần quyền của chủ giọng khi clone.", role="hint", wrap=True))
        left.addWidget(eng)

        gen = Card("🎛  Thông số tạo giọng", "blue", "Áp dụng cho mọi lần đọc bằng giọng VoxCPM2.")
        gg = QGridLayout()
        gg.setHorizontalSpacing(10)
        gg.setVerticalSpacing(8)
        self.vx_fields: dict[str, QWidget] = {}
        steps = QSpinBox()
        steps.setRange(4, 64)
        steps.setToolTip("Số bước (mặc định 10). 16–32 = mịn hơn nhưng chậm hơn.")
        cfg = QDoubleSpinBox()
        cfg.setRange(1.0, 5.0)
        cfg.setSingleStep(0.1)
        cfg.setDecimals(1)
        cfg.setToolTip("CFG (mặc định 2.0): cao hơn = bám sát văn bản và giọng mẫu hơn, quá cao dễ gắt tiếng.")
        seed = self._seed_box()
        for i, (key, text, w) in enumerate((("num_step", "Số bước", steps), ("guidance_scale", "CFG", cfg),
                                            ("seed", "🎲 Seed", seed))):
            gg.addWidget(label(text, role="field"), i // 2, (i % 2) * 2)
            gg.addWidget(w, i // 2, (i % 2) * 2 + 1)
            self.vx_fields[key] = w
        gg.setColumnStretch(1, 1)
        gg.setColumnStretch(3, 1)
        gen.add(gg)
        norm = QCheckBox("🔢 Đọc số thành chữ")
        norm.setToolTip("2345 → “hai nghìn ba trăm…” theo ngôn ngữ của giọng. Bật nếu model đọc sai các con số.")
        self.vx_fields["normalize_text"] = norm
        gen.add(norm)
        gr = QHBoxLayout()
        gr.addWidget(button("↺ Về mặc định", size="small", tint="amber", slot=self._vx_reset))
        gr.addStretch()
        gen.add(gr)
        left.addWidget(gen)
        left.addWidget(self._pause_card(self.vx_fields, lambda: self._vx_reset(pause=True), "VoxCPM2"))
        left.addStretch()
        lw = QWidget()
        lw.setLayout(left)
        row.add(lw, 0, 470)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        des = Card("🎨  Tạo giọng bằng lời mô tả (không cần file mẫu)", "pink",
                   "Tả giọng bạn muốn bằng tiếng Anh (giới tính, tuổi, chất giọng, cảm xúc, nhịp). Mỗi lần bấm ra một giọng "
                   "khác nhau — ưng giọng nào thì Lưu để dùng lại đúng giọng đó.")
        preset = QComboBox()
        preset.addItem("💡 Chọn mô tả gợi ý…", "")
        for vn, en in DESCRIPTIONS:
            preset.addItem(vn, en)
        preset.activated.connect(lambda _i: preset.currentData() and self.vox_desc.setPlainText(preset.currentData()))
        des.add(preset)
        self.vox_desc = QTextEdit()
        self.vox_desc.setAcceptRichText(False)
        self.vox_desc.setFixedHeight(62)
        self.vox_desc.setPlaceholderText("Ví dụ: A middle-aged man with a deep, calm narrator voice")
        des.add(self.vox_desc)
        lg = QGridLayout()
        lg.setHorizontalSpacing(10)
        lg.setVerticalSpacing(8)
        self.vox_lang = QComboBox()
        for lbl, code in LANGUAGES["VoxCPM2"]:
            self.vox_lang.addItem(lbl, code)
        self.vox_lang.setCurrentIndex(max(0, self.vox_lang.findData("en")))
        self.vox_lang.currentIndexChanged.connect(lambda _: self._vox_lang_changed())
        self.vox_name = QLineEdit()
        self.vox_name.setPlaceholderText("Tên giọng khi lưu, ví dụ: Người dẫn chuyện")
        lg.addWidget(label("🌐 Ngôn ngữ", role="field"), 0, 0)
        lg.addWidget(self.vox_lang, 0, 1)
        lg.addWidget(label("🏷 Tên giọng", role="field"), 1, 0)
        lg.addWidget(self.vox_name, 1, 1)
        lg.setColumnStretch(1, 1)
        des.add(lg)
        des.add(label("Câu đọc thử (cũng là câu mẫu của giọng khi lưu)", role="muted"))
        self.vox_text = QTextEdit()
        self.vox_text.setAcceptRichText(False)
        self.vox_text.setFixedHeight(70)
        self.vox_text.setPlainText(DESIGN_TEXT["en"])
        des.add(self.vox_text)
        dr = QHBoxLayout()
        dr.setSpacing(8)
        self.vox_design_btn = button("▶   Tạo thử giọng", variant="pink", size="big", slot=self.vox_design, min_w=190)
        self.vox_save_btn = button("💾 Lưu vào thư viện", tint="green", slot=self.vox_save)
        self.vox_play_btn = button("🔊 Nghe lại", tint="cyan",
                                   slot=lambda: self.open_path((self.vox_last or {}).get("wav", "")))
        self.vox_save_btn.setEnabled(False)
        self.vox_play_btn.setEnabled(False)
        for b in (self.vox_design_btn, self.vox_save_btn, self.vox_play_btn):
            dr.addWidget(b)
        dr.addStretch()
        des.add(dr)
        self.vox_design_status = label("", role="hint", wrap=True)
        des.add(self.vox_design_status)
        right.addWidget(des)

        tips = Card("📚  Mẹo dùng VoxCPM2", "cyan")
        tips.add(label("• Clone giọng: trang 🧬 Clone giọng › 💎 VoxCPM2. Mẫu 5–15 giây, 1 người nói, rõ, kết thúc ở chỗ "
                       "nghỉ.\n"
                       "• Có chép đúng lời thoại của mẫu → giọng giống nhất, giữ cả nhịp và cảm xúc của mẫu.\n"
                       "• Để trống lời thoại → chỉ mượn chất giọng; có thể thêm Phong cách bằng tiếng Anh, ví dụ: calm, "
                       "slow storytelling.\n"
                       "• Cần card NVIDIA khoảng 8 GB VRAM. App chỉ giữ một model trong bộ nhớ: đổi qua lại giữa OmniVoice "
                       "và VoxCPM2 phải nạp lại model.\n"
                       "• Thẻ [laughter], [sigh] là của OmniVoice — VoxCPM2 có thể đọc chúng thành chữ.",
                       role="hint", wrap=True))
        right.addWidget(tips)
        right.addStretch()
        rw = QWidget()
        rw.setLayout(right)
        row.add(rw, 1)
        lay.addWidget(row)
        lay.addStretch()
        self.vox_last: dict | None = None
        self._vx_load_fields()
        for key, w in self.vx_fields.items():
            sig = w.toggled if isinstance(w, QCheckBox) else w.valueChanged
            sig.connect(lambda _v=None, k=key: self._vx_field_changed(k))
        return page

    # ---------------------------------------------------------------- settings
    def _vx_load_fields(self):
        opts = omni.vox_options(self.config)
        for key, w in self.vx_fields.items():
            w.blockSignals(True)
            w.setChecked(bool(opts[key])) if isinstance(w, QCheckBox) else w.setValue(opts[key])
            w.blockSignals(False)

    def _vx_field_changed(self, key: str):
        w = self.vx_fields[key]
        self.config = self.config_store.save({f"vx_{key}": w.isChecked() if isinstance(w, QCheckBox) else w.value()})

    def _vx_reset(self, pause: bool = False):
        """Each card resets only its own settings."""
        self.config = self.config_store.save({f"vx_{k}": v for k, v in omni.VOX_DEFAULTS.items()
                                              if (k in omni.PAUSE_DEFAULTS) == pause})
        self._vx_load_fields()
        self.log("↺ Khoảng nghỉ giữa câu của VoxCPM2 đã về mặc định." if pause else "↺ Thông số VoxCPM2 đã về mặc định.")

    def _vox_model(self) -> str:
        return (self.config.get("model_VoxCPM2") or "").strip() or omni.VOX_MODEL

    # ---------------------------------------------------------------- engine
    def _refresh_vox(self):
        if not hasattr(self, "vox_status"):
            return
        reason, base, ready = omni.unsupported_reason(), omni.is_installed(), omni.is_vox_installed()
        busy = self._omni_busy()
        if reason:
            status, detail = "❌ Máy này không chạy được VoxCPM2", reason
        elif ready:
            run = omni.ENGINE.running()
            using = run and "vox" in omni.ENGINE.model.lower()
            status = "🟢 Đã cài • " + (f"đang chạy trên {omni.ENGINE.device or 'máy'}" if using else
                                       "đang nghỉ (tự bật khi cần)")
            info = omni.vox_info()
            detail = f"VoxCPM {info.get('voxcpm', omni.VOXCPM_VERSION)}  •  dùng chung bộ máy OmniVoice\n📁 {omni.ROOT}"
        else:
            status = "⚪ Chưa cài VoxCPM2"
            detail = ("Bộ máy OmniVoice đã có sẵn nên chỉ cần thêm vài thư viện nhỏ (khoảng 1 phút). "
                      if base else "App sẽ cài bộ máy chung (Python, PyTorch — vài GB) rồi thêm VoxCPM2. ") + \
                "Model khoảng 5 GB được tải ở lần đọc đầu tiên."
        self.vox_status.setText(status)
        self.vox_detail.setText(detail)
        if not busy:
            self.vox_install_btn.setText("⬇   Cài lại VoxCPM2" if ready else "⬇   Cài đặt VoxCPM2")
            self.vox_install_btn.setEnabled(not reason)
        self.vox_load_btn.setEnabled(ready and not busy)
        self.vox_stop_btn.setEnabled(omni.ENGINE.running() and not busy)
        self.vox_remove_btn.setEnabled(ready and not busy and not omni.fake_mode())
        self.vox_design_btn.setEnabled(not busy)

    def vox_install(self):
        if self._omni_busy():
            self.omni_worker.cancel()
            self.vox_install_btn.setEnabled(False)
            self.log("⏹ Đang dừng cài đặt…")
            return
        if self._busy():
            QMessageBox.warning(self, "Đang có tác vụ chạy", "Hãy chờ tác vụ đang chạy xong rồi cài VoxCPM2.")
            return
        hardware = self.config.get("ov_hardware", "auto")
        need = ("Bộ máy chung đã có sẵn: chỉ thêm vài thư viện nhỏ." if omni.is_installed() else
                f"Chưa có bộ máy chung: app sẽ tải Python, PyTorch và OmniVoice trước (khoảng "
                f"{omni.torch_plan(hardware)['gb']} GB trống, 5–30 phút tùy mạng).")
        if QMessageBox.question(self, "Cài VoxCPM2", f"{need}\n\nModel VoxCPM2 khoảng 5 GB sẽ tải ở lần đọc đầu tiên. Nên có "
                                "card NVIDIA khoảng 8 GB VRAM.\n\nBắt đầu cài?") != QMessageBox.StandardButton.Yes:
            return
        self.vox_install_btn.setText("⏹   Dừng cài đặt")
        self.vox_progress.setRange(0, 100)
        self.vox_progress.setValue(0)
        self.vox_progress.show()

        def job(log, cancelled, progress):
            return omni.install_vox(log, cancelled, progress, hardware)

        def ok(info):
            self.log(f"✅ Đã cài VoxCPM {info.get('voxcpm')}. Vào 🧬 Clone giọng hoặc tạo giọng bằng mô tả để bắt đầu.")
            QMessageBox.information(self, "Đã cài VoxCPM2", "✅ VoxCPM2 đã sẵn sàng.\n\nLần đọc đầu tiên sẽ tải model về máy "
                                    "(khoảng 5 GB), các lần sau chạy ngay.")

        def bad(err):
            self.log("❌ Cài VoxCPM2 không thành công: " + err)
            if "Đã dừng" not in err:
                QMessageBox.critical(self, "Cài VoxCPM2 thất bại", err[:1500])

        def fin():
            self.vox_progress.hide()
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(job, ok, bad, progress=self.vox_progress.setValue, finished=fin)
        self._refresh_omni()

    def vox_load(self):
        if not self._provider_ready("VoxCPM2") or self._omni_busy():
            return
        model = self._vox_model()
        self.vox_progress.setRange(0, 0)
        self.vox_progress.show()

        def job(log, cancelled, progress):
            return omni.ENGINE.request({"cmd": "vox_load", "model": model}, log=log, cancel=cancelled)

        def fin():
            self.vox_progress.hide()
            self.vox_progress.setRange(0, 100)
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(job, lambda _r: self.log(f"✅ VoxCPM2 đã nạp model {model}."),
                                     lambda e: (self.log("❌ Nạp model VoxCPM2 lỗi: " + e),
                                                "Đã dừng" in e or QMessageBox.critical(self, "Nạp model thất bại", e[:1500])),
                                     finished=fin)
        self._refresh_omni()

    def vox_uninstall(self):
        if self._busy():
            QMessageBox.warning(self, "Đang có tác vụ chạy", "Hãy chờ tác vụ đang chạy xong rồi gỡ VoxCPM2.")
            return
        if QMessageBox.question(self, "Gỡ VoxCPM2", "Xóa VoxCPM2 và model của nó (khoảng 5 GB)?\n\nBộ máy OmniVoice và các "
                                "giọng đã lưu được giữ lại.") != QMessageBox.StandardButton.Yes:
            return

        def fin():
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(lambda log, cancelled, progress: omni.uninstall_vox(),
                                     lambda _r: self.log("🗑 Đã gỡ VoxCPM2."),
                                     lambda e: self.log("❌ Gỡ VoxCPM2 lỗi: " + e), finished=fin)
        self._refresh_omni()

    # ---------------------------------------------------------------- voice from a description
    def _vox_lang_changed(self):
        cur = self.vox_text.toPlainText().strip()
        if cur in DESIGN_TEXT.values() or not cur:
            self.vox_text.setPlainText(DESIGN_TEXT.get(self.vox_lang.currentData(), DESIGN_TEXT["en"]))

    def vox_design(self):
        if not self._provider_ready("VoxCPM2"):
            return
        text, desc = self.vox_text.toPlainText().strip(), " ".join(self.vox_desc.toPlainText().split())
        if not text or not desc:
            QMessageBox.warning(self, "Thiếu nội dung", "Hãy nhập lời mô tả giọng và câu đọc thử.")
            return
        lang, model = self.vox_lang.currentData() or "", self._vox_model()
        options = {**omni.vox_options(self.config)}
        out = APP_DIR / "preview" / f"voxdesign_{datetime.now():%H%M%S}.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        cfg = dict(self.config)
        text = speech.drop_marks(text)
        self.vox_design_btn.setEnabled(False)
        self.vox_design_btn.setText("⏳   Đang tạo…")
        self.vox_design_status.setText("")
        self.log(f"🎨 Tạo giọng VoxCPM2: {desc}…")

        def job(log, cancelled, progress):
            return build_provider("VoxCPM2", {}, cfg, log=log, cancel=cancelled).design(
                text, desc, str(out), language=lang, model=model, options=options)

        def ok(path):
            self.vox_last = {"wav": path, "text": text, "desc": desc, "language": lang}
            self.vox_save_btn.setEnabled(True)
            self.vox_play_btn.setEnabled(True)
            self.vox_design_status.setText("✅ Đã tạo giọng thử. Ưng thì đặt tên và bấm 💾 Lưu; chưa ưng thì bấm Tạo thử lần nữa.")
            self.vox_design_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['ok']}")
            self.log(f"✅ Giọng thử: {path}")
            self.open_path(path)

        def bad(err):
            self.vox_design_status.setText("❌ " + err)
            self.vox_design_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']}")
            self.log("❌ Tạo giọng lỗi: " + err)

        def fin():
            self.vox_design_btn.setText("▶   Tạo thử giọng")
            self.vox_design_btn.setEnabled(True)
            self._refresh_omni()

        self._run(job, ok, bad, finished=fin)

    def vox_save(self):
        d = self.vox_last
        if not d or not Path(d["wav"]).is_file():
            return
        name = self.vox_name.text().strip() or ("VoxCPM2: " + d["desc"])[:60]
        cfg, model = dict(self.config), self._vox_model()
        self.vox_save_btn.setEnabled(False)

        def job(log, cancelled, progress):
            p = build_provider("VoxCPM2", {}, cfg, log=log, cancel=cancelled)
            return p.clone_voice(d["wav"], name, d["language"], ref_text=d["text"], model=model), p.last_ref_text

        def ok(res):
            voice_id, ref_text = res
            self._add_voice("VoxCPM2", voice_id, name, d["language"],
                            {"ov_kind": "design", "instruct": "", "design": d["desc"], "ref_text": ref_text})
            self.refresh_voices()
            self.vox_last = None
            self.vox_play_btn.setEnabled(False)
            self.vox_name.clear()
            self.vox_design_status.setText(f"✅ Đã lưu “{name}” vào thư viện — chọn nó ở trang Đọc văn bản / Hàng loạt.")
            self.log(f"✅ Đã lưu giọng VoxCPM2: {name} → {voice_id}")
            self.use_voice_id("VoxCPM2", voice_id, switch=False)

        def bad(err):
            self.vox_save_btn.setEnabled(True)
            self.log("❌ Lưu giọng lỗi: " + err)
            QMessageBox.critical(self, "Lưu giọng thất bại", err[:1500])

        self._run(job, ok, bad)
