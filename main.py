from __future__ import annotations

import html
import os
import subprocess
import random
import sys
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QTextEdit, QVBoxLayout, QWidget,
)

from storage import (APP_DIR, APP_NAME, APP_VERSION, LOG_PATH, REMOVED_PROVIDERS, ConfigStore, SecretStore,
                     VoiceStore, load_pronunciation, migrate, save_pronunciation)
from theme import (ACCENTS, LOG_COLORS, PROVIDER_ACCENT, PROVIDER_ICON, STATUS_COLORS, YOUWEE_THEMES,
                   build_stylesheet, load_fonts, make_arrow_icons, youwee_colors)
from media import VIDEO_SIZES, find_ffmpeg, make_video
from providers import (DELIVERY, FREE_PROVIDERS, INSTRUCTION_MODELS, LANGUAGES, LICENSE_NOTE, MODELS, SPEED_RANGE,
                       build_provider, language_label)
from utils import DESIGN_TEXT, PREVIEW_TEXT, fmt_duration, parse_row_selection, safe_filename, sample_hint, split_text, validate_voice_sample
import excel_io
import omni
import quality
import usage
from widgets import (TOTAL_COLOR, Card, ChoiceRow, GlowBackground, GradientLabel, ResponsiveRow, StatTile,
                     UsageBarChart, UsageDonut, button, label)
from vox_page import VoxPageMixin
from workers import BatchWorker, FuncWorker, produce_outputs
import updater
from app_info import GITHUB_REPO

FORMAT_OPTIONS = [("mp3", "🎵  MP3", "blue"), ("mp4", "🎬  MP4", "pink"), ("both", "🎵+🎬  Cả hai", "violet")]
STATUS_TEXT = {"pending": "⏺ Chờ", "running": "⏳ Đang chạy", "ok": "✅ Xong", "error": "❌ Lỗi",
               "skipped": "⏭ Bỏ qua", "stopped": "⏹ Đã dừng", "unselected": "· Không chạy lần này"}
# batch table columns
B_STT, B_ROW, B_NAME, B_TEXT, B_CHARS, B_STATUS, B_VOICE = range(7)     # B_VOICE is hidden until a column is chosen
NAV = [
    ("🧬", "Clone giọng", "violet"),
    ("🗣", "Đọc văn bản", "blue"),
    ("📊", "Hàng loạt Excel", "green"),
    ("🎬", "Video MP4", "pink"),
    ("🌍", "OmniVoice", "violet"),
    ("💎", "VoxCPM2", "cyan"),
    ("⚙", "Cài đặt API", "amber"),
    ("📈", "Mức dùng", "violet"),
    ("🔄", "Cập nhật", "teal"),
    ("📖", "Hướng dẫn", "cyan"),
]
(PAGE_CLONE, PAGE_TTS, PAGE_BATCH, PAGE_VIDEO, PAGE_OMNI, PAGE_VOX, PAGE_SETTINGS, PAGE_USAGE, PAGE_UPDATE,
 PAGE_GUIDE) = range(10)
UI_STYLES = [("classic", "🎨  Cổ điển (nhiều màu)", "violet"), ("youwee", "🧊  Youwee (kính mờ, 1 màu nhấn)", "blue")]
OMNI_URL = "https://github.com/k2-fsa/OmniVoice"
VIEW_FOR_DAYS = {1: "24h", 7: "7d", 30: "30d", 90: "90d"}
UPDATE_EVERY_MS = 6 * 3600 * 1000


def resource_path(rel: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base / rel)


def unique_stem(folder: str, stem: str, exts: list[str]) -> str:
    stem = safe_filename(stem, "tts_output")
    cand, i = stem, 2
    while any((Path(folder) / f"{cand}{e}").exists() for e in exts):
        cand = f"{stem}_{i}"
        i += 1
    return cand


def exts_for(fmt: str) -> list[str]:
    return {"mp3": [".mp3"], "mp4": [".mp4"], "both": [".mp3", ".mp4"]}[fmt]


class MainWindow(VoxPageMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.config_store = ConfigStore()
        self.voice_store = VoiceStore()
        self.secret_store = SecretStore()
        self.config = self.config_store.load()
        dropped = 0
        if int(self.config.get("defaults_rev") or 0) < 3:      # 3.0: MiniMax was removed
            dropped = self.voice_store.drop_providers(REMOVED_PROVIDERS)
            self.secret_store.set("minimax_api_key", "")
        mig = migrate(self.config)
        if mig:
            self.config = self.config_store.save(mig)
        self.mode = self.config.get("theme", "dark") if self.config.get("theme") in ("dark", "light") else "dark"

        self.workers: set = set()
        self.responsive: list[ResponsiveRow] = []
        self.clone_worker = self.tts_worker = self.batch_worker = None
        self.batch_path = ""
        self.batch_tasks: list[dict] = []
        self.batch_state: list[str] = []
        self._painted: list = []
        self.batch_shown_dir = ""               # where the files of the rows in the table are
        self.batch_map: list[int] = []
        self.batch_detail: list[str] = []
        self.batch_notes: dict[int, list] = {}   # row -> why it is worth listening to again
        self.batch_book: excel_io.Workbook | None = None
        self.lexicon = load_pronunciation()
        self._log_lines: list[str] = []
        self._log_file = None
        self._log_timer = QTimer(self)
        self._log_timer.setSingleShot(True)
        self._log_timer.timeout.connect(self._flush_log)
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.timeout.connect(self._update_counter)
        self._count_next = 0.0
        self._usage_memo: tuple = (None, None)
        self._usage_dirty = False
        self.last_outputs: list[str] = []
        self.latest_release = None
        self.batch_selected: set[int] = set()   # 0-based task indexes chosen by the STT filter
        self.queue_jobs: list[dict] = []        # "Hàng chờ": batch jobs, each with its own settings + folder
        self.queue_pos: int | None = None       # index of the job running now (None = queue not running)
        self._queue_stop = False
        self.iw_opts: dict[str, dict] = {}
        self.ov_boxes: dict[str, QWidget] = {}
        self.ov_fields: dict[str, QWidget] = {}
        self.design_last: dict | None = None
        self.omni_worker = None
        self.update_worker = None
        self._quitting_for_update = False

        self._build_ui()
        self.apply_theme(self.mode)
        self._load_settings()
        self.refresh_voices()
        self._refresh_chips()
        self._restore_geometry()
        self.log(f"🎙 {APP_NAME} {APP_VERSION} sẵn sàng. Dữ liệu lưu tại: {APP_DIR}")
        if dropped:
            self.log(f"ℹ Bản 3.0 đã bỏ MiniMax: {dropped} giọng MiniMax được gỡ khỏi thư viện "
                     f"(bản lưu: {APP_DIR / 'voices_removed.json'}).")
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(lambda: self.check_updates(silent=True))
        if self.config.get("auto_update", True) and not os.getenv("TTS_SELFCHECK") and not os.getenv("TTS_NO_UPDATE_CHECK"):
            QTimer.singleShot(6000, lambda: self.check_updates(silent=True))
            self.update_timer.start(UPDATE_EVERY_MS)
        self._refresh_usage()
        if (self.config.get("inworld_auto_sync", True) and self._secrets()["inworld_api_key"]
                and not os.getenv("TTS_SELFCHECK")):
            QTimer.singleShot(2500, lambda: self.sync_inworld_voices(silent=True))
        if not self.voice_store.list():
            self.log("💡 Bắt đầu: dùng miễn phí với 🌍 OmniVoice (cài bộ máy một lần), hoặc vào ⚙ Cài đặt API "
                     "nhập key Inworld → 🧬 Clone giọng.")

    # ================================================================ layout
    def _build_ui(self):
        central = self.central = GlowBackground()
        central.setObjectName("Central")
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 8)
        root.setSpacing(12)
        root.addWidget(self._header())

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._sidebar())

        self.stack = QStackedWidget()
        for builder in (self._page_clone, self._page_tts, self._page_batch, self._page_video, self._page_omni,
                        self._page_vox, self._page_settings, self._page_usage, self._page_update, self._page_guide):
            self.stack.addWidget(builder())

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.stack)
        splitter.addWidget(self._log_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([740, 110])
        self.splitter = splitter
        body.addWidget(splitter, 1)
        root.addLayout(body, 1)
        self.setCentralWidget(central)

        self.status_label = QLabel("Sẵn sàng")
        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().addPermanentWidget(QLabel(f"📁 {APP_DIR}"))
        self.go(PAGE_CLONE if not self.voice_store.list() else PAGE_TTS)

    def _header(self):
        head = QFrame()
        head.setObjectName("Header")
        lay = QHBoxLayout(head)
        lay.setContentsMargins(18, 10, 16, 10)
        lay.setSpacing(12)
        logo = QLabel()
        logo.setObjectName("Logo")
        pm = QPixmap(resource_path("assets/app.png"))
        if pm.isNull():
            logo.setText("🎙")
        else:
            logo.setPixmap(pm.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        t = self.app_title = GradientLabel(APP_NAME)
        t.setObjectName("AppTitle")
        s = QLabel("Clone giọng  •  Đọc văn bản  •  MP3 / MP4 hàng loạt từ Excel")
        s.setObjectName("AppSub")
        tv.addWidget(t)
        tv.addWidget(s)
        lay.addLayout(tv)
        # Chips live in a box that never forces the window wider; chips that
        # do not fit are hidden in _apply_responsive().
        self.chip_box = QWidget()
        self.chip_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        cb = QHBoxLayout(self.chip_box)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(8)
        cb.addStretch()
        self.chip_ffmpeg = label("", chip="true")
        self.chip_inworld = label("", chip="true")
        self.chip_omni = label("", chip="true")
        self.chip_omni.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chip_omni.mousePressEvent = lambda _e: self.go(PAGE_OMNI)
        self.chip_voices = label("", chip="true")
        self.chip_usage = label("", chip="true")
        self.chip_usage.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chip_usage.mousePressEvent = lambda _e: self.go(PAGE_USAGE)
        for c in (self.chip_usage, self.chip_voices, self.chip_inworld, self.chip_omni, self.chip_ffmpeg):
            cb.addWidget(c)
        lay.addWidget(self.chip_box, 1)
        self.update_chip = QPushButton("⬆  Có bản mới")
        self.update_chip.setObjectName("UpdateChip")
        self.update_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_chip.setToolTip("Bấm để xem và cài bản mới")
        self.update_chip.clicked.connect(lambda: self.go(PAGE_UPDATE))
        self.update_chip.hide()
        lay.addWidget(self.update_chip)
        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("ThemeBtn")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(lambda: self.apply_theme("light" if self.mode == "dark" else "dark", save=True))
        lay.addWidget(self.theme_btn)
        return head

    def _sidebar(self):
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(212)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(10, 14, 10, 12)
        lay.setSpacing(4)
        cap = QLabel("  CHỨC NĂNG")
        cap.setObjectName("SideCaption")
        lay.addWidget(cap)
        self.nav_buttons: list[QPushButton] = []
        for i, (icon, text, accent) in enumerate(NAV):
            if i == PAGE_SETTINGS:
                lay.addSpacing(10)
                c2 = QLabel("  HỆ THỐNG")
                c2.setObjectName("SideCaption")
                lay.addWidget(c2)
            b = QPushButton(f"{icon}   {text}")
            b.setProperty("nav", True)
            b.setProperty("accent", accent)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, idx=i: self.go(idx))
            lay.addWidget(b)
            self.nav_buttons.append(b)
        lay.addStretch()
        tip = label("💡 Mẹo: giữ chuột trên nút để xem giải thích.", role="hint", wrap=True)
        lay.addWidget(tip)
        v = QLabel(f"  Phiên bản {APP_VERSION}")
        v.setObjectName("Version")
        lay.addWidget(v)
        return side

    def go(self, idx: int):
        self.stack.setCurrentIndex(idx)
        if idx in (PAGE_OMNI, PAGE_VOX):
            self._refresh_omni()
        if idx == PAGE_USAGE and self._usage_dirty:
            self._refresh_usage()
        if idx == PAGE_VIDEO:
            QTimer.singleShot(0, self._update_video_preview)
        for i, b in enumerate(self.nav_buttons):
            b.setChecked(i == idx)

    def _page(self, icon: str, title: str, desc: str, accent: str):
        page = QWidget()
        page.setObjectName("Page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("Page")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(4, 2, 8, 6)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        badge = QLabel(icon)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(46, 46)
        badge.setProperty("pagebadge", accent)
        head.addWidget(badge)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        d = QLabel(desc)
        d.setObjectName("PageDesc")
        d.setWordWrap(True)
        tv.addWidget(t)
        tv.addWidget(d)
        head.addLayout(tv, 1)
        lay.addLayout(head)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page, lay, head

    # ---------------------------------------------------------------- shared voice widgets
    def _voice_row(self, combo: QComboBox):
        r = QHBoxLayout()
        r.setSpacing(6)
        r.addWidget(combo, 1)
        r.addWidget(button("☁", size="small", tint="teal",
                           tip="Duyệt giọng Inworld: lọc ngôn ngữ/giới tính, nghe thử, dùng ngay",
                           slot=lambda: self.import_voices("Inworld", kind="Tất cả")))
        return r

    def _iw_options_box(self, key: str, model_combo: QComboBox) -> QWidget:
        """Inworld-only settings like the Playground: Delivery, audio quality, instruction."""
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        delivery = QComboBox()
        for code, text, _t in DELIVERY:
            delivery.addItem(text, code)
        delivery.setToolTip("Giống thanh Delivery trên Inworld Playground:\n"
                            "Ổn định = đều giọng, ít biến tấu • Cân bằng = mặc định • Sáng tạo = biểu cảm, đa dạng hơn")
        enhance = QCheckBox("✨ Tăng chất lượng (khử nhiễu)")
        enhance.setToolTip("Bật enhanceGeneration của Inworld: lọc nhiễu, giảm tạp âm trong audio tạo ra.")
        instruction = QLineEdit()
        instruction.setPlaceholderText("Ví dụ: đọc chậm rãi, ấm áp như kể chuyện")
        instruction.setToolTip("Chỉ dẫn phong cách đọc — chỉ model inworld-tts-2 hỗ trợ.")
        g.addWidget(label("🎭 Delivery", role="field"), 0, 0)
        g.addWidget(delivery, 0, 1)
        ins_label = label("💬 Chỉ dẫn", role="field")
        g.addWidget(ins_label, 1, 0)
        g.addWidget(instruction, 1, 1)
        g.addWidget(enhance, 2, 1)
        g.setColumnStretch(1, 1)
        self.iw_opts[key] = {"box": box, "delivery": delivery, "enhance": enhance, "instruction": instruction,
                             "ins_label": ins_label, "model": model_combo}
        model_combo.currentTextChanged.connect(lambda _: self._sync_iw_options(key))
        return box

    def _ov_options_box(self, key: str) -> QWidget:
        """Shown instead of the Inworld options when the chosen voice runs on this computer."""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        r = QHBoxLayout()
        r.setSpacing(8)
        box.tags = None
        if key == "tts":
            tags = box.tags = QComboBox()
            tags.addItem("➕ Chèn tiếng động…", "")
            for tag, text in omni.NONVERBAL_TAGS:
                tags.addItem(f"{tag}   {text}", tag)
            tags.setToolTip("Chèn thẻ tiếng động (cười, thở dài, ngạc nhiên…) vào vị trí con trỏ trong văn bản.")
            tags.activated.connect(lambda _i, c=tags: self._insert_tag(c))
            r.addWidget(tags, 1)
        box.settings = button("🎛 Thông số OmniVoice", size="small", tint="violet",
                              slot=lambda: self.go(PAGE_VOX if box.provider == "VoxCPM2" else PAGE_OMNI),
                              tip="Số bước, seed, khoảng nghỉ… áp dụng cho mọi lần đọc bằng model này")
        box.provider = "OmniVoice"
        r.addWidget(box.settings)
        r.addStretch()
        v.addLayout(r)
        box.note = label("", role="hint", wrap=True)
        v.addWidget(box.note)
        self.ov_boxes[key] = box
        return box

    def _sync_ov_box(self, key: str, provider: str):
        box = self.ov_boxes.get(key)
        if not box:
            return
        box.setVisible(provider in FREE_PROVIDERS)
        if provider in FREE_PROVIDERS:
            box.provider = provider
            box.settings.setText(f"🎛 Thông số {provider}")
            box.note.setText("📜 " + LICENSE_NOTE[provider])
            if box.tags is not None:
                box.tags.setVisible(provider == "OmniVoice")

    @staticmethod
    def _seed_box() -> QSpinBox:
        w = QSpinBox()
        w.setRange(0, 2 ** 31 - 1)
        w.setSpecialValueText("Ngẫu nhiên")
        w.setToolTip("Ngẫu nhiên: mỗi lần đọc hơi khác nhau. Đặt một số cố định: đọc lại cùng văn bản, cùng giọng, cùng "
                     "thông số trên cùng máy sẽ ra gần như y hệt.\nMuốn có lại một bản đã ưng: chép số sau 🎲 trong Nhật ký "
                     "vào đây.")
        return w

    # ---------------------------------------------------------------- 3.4: loudness, dictionary, checks
    def _loudness_combo(self) -> QComboBox:
        c = QComboBox()
        for key, _lufs, text in quality.LOUDNESS:
            c.addItem(text, key)
        c.setCurrentIndex(max(0, c.findData(self.config.get("loudness", "off"))))
        c.setToolTip("Đưa mọi file về cùng một độ to: đo cả file rồi tăng/giảm đều, giữ nguyên độ dài và sắc thái giọng.\n"
                     "YouTube tự hạ video to hơn −14 LUFS, nên −14 là mức hợp lý cho video.")
        c.currentIndexChanged.connect(lambda _i, box=c: self._save_shared("loudness", box.currentData()))
        return c

    def _shared_check(self, key: str, text: str, tip: str) -> QCheckBox:
        c = QCheckBox(text)
        c.setToolTip(tip)
        c.setChecked(bool(self.config.get(key)))
        c.toggled.connect(lambda on, k=key: self._save_shared(k, bool(on)))
        return c

    def _save_shared(self, key: str, value):
        """A setting shown on both reading pages."""
        self.config = self.config_store.save({key: value})
        for name in ("tts_loudness", "batch_loudness"):
            box = getattr(self, name, None)
            if key == "loudness" and box is not None and box.currentData() != value:
                box.blockSignals(True)
                box.setCurrentIndex(max(0, box.findData(value)))
                box.blockSignals(False)
        if key == "check_words" and value and not omni.is_installed():
            self.log("⚠ So lời đọc với văn bản cần Whisper trong bộ máy OmniVoice/VoxCPM2 — hãy cài ở trang 🌍 OmniVoice. "
                     "Chưa cài thì app chỉ kiểm tra tín hiệu âm thanh.")

    def _dictionary_button(self, size: str | None = None) -> QPushButton:
        b = button("", tint="blue", size=size, slot=self.open_dictionary,
                   tip="Dạy app đọc đúng tên riêng, từ khó. Dùng cho mọi giọng, ở cả Đọc văn bản lẫn Hàng loạt")
        self.dict_buttons = getattr(self, "dict_buttons", []) + [b]
        self._label_dictionary()
        return b

    def _label_dictionary(self):
        n = sum(e["on"] for e in self.lexicon)
        for b in getattr(self, "dict_buttons", []):
            b.setText("📖 Từ điển phát âm" + (f" ({n})" if n else ""))

    def open_dictionary(self):
        from dialogs import PronunciationDialog

        combo = self.batch_voice if self.stack.currentIndex() == PAGE_BATCH else self.tts_voice
        voice = self._voice_from_combo(combo) or {}

        def speak(text, entries):
            if voice:
                self._preview_voice(voice["provider"], voice["provider_voice_id"], voice.get("local_name", ""),
                                    voice.get("language", ""), "thu_phat_am", text=text, lexicon=entries)

        dlg = PronunciationDialog(self.lexicon, self.voice_store.list(), self, language=voice.get("language", ""),
                                  voice_id=voice.get("provider_voice_id", ""), speak=speak)
        if dlg.exec():
            self.set_dictionary(dlg.entries)

    def set_dictionary(self, entries: list[dict]):
        try:
            save_pronunciation(entries)
        except OSError as exc:
            QMessageBox.critical(self, "Không lưu được từ điển", str(exc))
            return
        self.lexicon = load_pronunciation()
        self._label_dictionary()
        self.log(f"📖 Đã lưu từ điển phát âm: {len(self.lexicon)} mục.")

    def _insert_text(self, text: str):
        self.tts_text.insertPlainText(text)
        self.tts_text.setFocus()

    def _insert_tag(self, combo: QComboBox):
        tag = combo.currentData()
        combo.setCurrentIndex(0)
        if tag:
            self.tts_text.insertPlainText(tag + " ")
            self.tts_text.setFocus()

    def _ov_options(self, voice: dict | None = None) -> dict:
        """Generation settings of the OmniVoice page + the instruct saved with the voice."""
        return {**omni.gen_options(self.config), "instruct": (voice or {}).get("instruct", "")}

    def _ov_model(self) -> str:
        return (self.config.get("model_OmniVoice") or "").strip() or omni.DEFAULT_MODEL

    def _voice_options(self, voice: dict, key: str = "batch", model: str = "") -> dict:
        """The settings that travel with one voice."""
        prov = voice["provider"]
        if prov == "OmniVoice":
            return self._ov_options(voice)
        if prov == "VoxCPM2":
            return {**omni.vox_options(self.config), "instruct": voice.get("instruct", ""),
                    "ref_text": voice.get("ref_text", "")}
        options = self._iw_options(key)
        if model not in INSTRUCTION_MODELS:
            options["instruction"] = ""
        return options

    def _model_for(self, prov: str) -> str:
        saved = (self.config.get(f"model_{prov}") or "").strip()
        return saved if saved in MODELS[prov] or (saved and prov in FREE_PROVIDERS) else MODELS[prov][0]

    def _provider_ready(self, prov: str) -> bool:
        """Inworld needs its API key, the local models need their engine installed."""
        if prov == "VoxCPM2":
            if omni.is_vox_installed():
                return True
            self.go(PAGE_VOX)
            QMessageBox.warning(self, "Chưa cài VoxCPM2", "Giọng VoxCPM2 chạy trên máy của bạn nên cần cài một lần.\n"
                                "Bấm “⬇ Cài đặt VoxCPM2” ở trang 💎 VoxCPM2.")
            return False
        if prov == "OmniVoice":
            if omni.is_installed():
                return True
            self.go(PAGE_OMNI)
            QMessageBox.warning(self, "Chưa cài OmniVoice",
                                "Giọng OmniVoice chạy trên máy của bạn nên cần cài bộ máy một lần.\n"
                                "Bấm “⬇ Cài đặt bộ máy” ở trang 🌍 OmniVoice.")
            return False
        if self._secrets()["inworld_api_key"]:
            return True
        self.go(PAGE_SETTINGS)
        QMessageBox.warning(self, "Thiếu API key", f"Hãy nhập API key {prov} ở trang Cài đặt.")
        return False

    def _sync_iw_options(self, key: str):
        o = self.iw_opts.get(key)
        if not o:
            return
        combo = self.tts_voice if key == "tts" else self.batch_voice
        voice = self._voice_from_combo(combo)
        is_iw = bool(voice) and voice.get("provider") == "Inworld"
        o["box"].setVisible(is_iw)
        self._sync_ov_box(key, (voice or {}).get("provider", ""))
        model = o["model"].currentText().strip()
        ok = model in INSTRUCTION_MODELS
        o["instruction"].setEnabled(ok)
        o["ins_label"].setEnabled(ok)
        o["instruction"].setPlaceholderText("Ví dụ: đọc chậm rãi, ấm áp như kể chuyện" if ok
                                            else "Chỉ dùng được với model inworld-tts-2")
        if key == "tts":
            self._update_counter()
        elif hasattr(self, "batch_rows_hint"):
            self._apply_row_selection()

    def _iw_options(self, key: str) -> dict:
        o = self.iw_opts[key]
        return {"delivery": o["delivery"].currentData() or "BALANCED", "enhance": o["enhance"].isChecked(),
                "instruction": o["instruction"].text().strip()}

    def _save_iw_options(self, key: str):
        o = self._iw_options(key)
        self.config = self.config_store.save({"iw_delivery": o["delivery"], "iw_enhance": o["enhance"],
                                              "iw_instruction": o["instruction"]})
        other = "batch" if key == "tts" else "tts"
        self._set_iw_options(other, o)

    def _set_iw_options(self, key: str, o: dict):
        w = self.iw_opts.get(key)
        if not w:
            return
        idx = w["delivery"].findData(o.get("delivery") or "BALANCED")
        w["delivery"].setCurrentIndex(max(0, idx))
        w["enhance"].setChecked(bool(o.get("enhance")))
        w["instruction"].setText(o.get("instruction") or "")

    # ---------------------------------------------------------------- clone
    def _page_clone(self):
        page, lay, _ = self._page("🧬", "Clone giọng nói",
                                  "Tải lên một đoạn giọng mẫu → nhận Voice ID dùng lại mãi mãi cho mọi lần đọc.",
                                  "violet")
        row = ResponsiveRow(1000)
        self.responsive.append(row)

        form = Card("Tạo giọng mới", "violet")
        form.add(label("① Chọn nhà cung cấp", role="field"))
        self.clone_provider = ChoiceRow([("Inworld", "🌊  Inworld", "teal"),
                                         ("OmniVoice", "🌍  OmniVoice", "violet"),
                                         ("VoxCPM2", "💎  VoxCPM2", "cyan")])
        self.clone_provider.changed.connect(self._clone_provider_changed)
        form.add(self.clone_provider)
        self.clone_rules = label("", role="hint", wrap=True)
        form.add(self.clone_rules)

        form.add(label("② File giọng mẫu", role="field"))
        sr = QHBoxLayout()
        self.clone_sample = QLineEdit()
        self.clone_sample.setPlaceholderText("Chọn file giọng mẫu…")
        self.clone_sample.editingFinished.connect(self._validate_sample)
        sr.addWidget(self.clone_sample, 1)
        sr.addWidget(button("📂 Chọn", tint="violet", slot=self._browse_clone_sample, tip="Chọn file giọng mẫu"))
        sr.addWidget(button("▶", tint="cyan", tip="Nghe file mẫu bằng trình phát mặc định",
                            slot=lambda: self.open_path(self.clone_sample.text())))
        form.add(sr)
        self.clone_sample_info = label("Mẫu tốt nhất: 1 người nói, rõ, không nhạc nền, không vang.",
                                       role="hint", wrap=True)
        form.add(self.clone_sample_info)

        form.add(label("③ Thông tin giọng", role="field"))
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.clone_name = QLineEdit()
        self.clone_name.setPlaceholderText("Ví dụ: Giọng nam MC")
        self.clone_language = QComboBox()
        g.addWidget(label("Tên giọng", role="muted"), 0, 0)
        g.addWidget(self.clone_name, 0, 1)
        g.addWidget(label("Ngôn ngữ", role="muted"), 1, 0)
        g.addWidget(self.clone_language, 1, 1)
        form.add(g)
        # OmniVoice only: transcript of the sample (empty = Whisper writes it) + optional instruct
        self.clone_ov_box = QWidget()
        ov = QVBoxLayout(self.clone_ov_box)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(6)
        ovh = QHBoxLayout()
        ovh.addWidget(label("Lời thoại trong file mẫu", role="muted"), 1)
        self.clone_transcribe = button("📝 Tự chép lời", size="small", tint="cyan", slot=self.transcribe_sample,
                                       tip="Để Whisper nghe file mẫu và chép lại lời — rồi bạn sửa nếu sai")
        ovh.addWidget(self.clone_transcribe)
        ov.addLayout(ovh)
        self.clone_ref_text = QTextEdit()
        self.clone_ref_text.setAcceptRichText(False)
        self.clone_ref_text.setFixedHeight(62)
        self.clone_ref_text.setPlaceholderText("Đúng từng chữ trong mẫu • trống = máy tự chép")
        self.clone_ref_text.setToolTip("Chép đúng từng chữ người trong file mẫu nói — lời thoại càng khớp, giọng clone càng "
                                       "giống. Để trống thì OmniVoice tự chép bằng Whisper khi clone (chậm hơn một chút).")
        ov.addWidget(self.clone_ref_text)
        self.clone_instruct = QLineEdit()
        self.clone_instruct.setPlaceholderText("Instruct (tuỳ chọn), ví dụ: female, low pitch")
        self.clone_instruct.setToolTip("Mô tả kèm theo giọng (giới tính, độ tuổi, cao độ, giọng địa phương…) bằng từ khoá "
                                       "của OmniVoice. Khớp với file mẫu thì clone ổn định hơn; thường để trống.")
        ov.addWidget(self.clone_instruct)
        form.add(self.clone_ov_box)
        self.clone_denoise = QCheckBox("🔇  Lọc tạp âm nền trong file mẫu")
        form.add(self.clone_denoise)
        self.clone_consent = QCheckBox("Tôi là chủ giọng nói này hoặc đã được\nngười nói đồng ý cho phép clone.")
        form.add(self.clone_consent)
        self.clone_button = button("🧬   Bắt đầu Clone giọng", variant="violet", size="big", slot=self.start_clone)
        form.add(self.clone_button)
        self.clone_busy = QProgressBar()
        self.clone_busy.setRange(0, 0)
        self.clone_busy.setTextVisible(False)
        self.clone_busy.setFixedHeight(8)
        self.clone_busy.hide()
        form.add(self.clone_busy)
        form.body.addStretch()
        row.add(form, 0, 410)

        lib = Card("Thư viện giọng của bạn", "blue")
        self.voice_count_badge = label("0", badge="blue")
        lib.head.insertWidget(2, self.voice_count_badge)
        self.voice_table = QTableWidget(0, 5)
        self.voice_table.setHorizontalHeaderLabels(["Tên giọng", "Nhà cung cấp", "Voice ID", "Ngôn ngữ", "Ngày tạo"])
        hh = self.voice_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.voice_table.setColumnWidth(0, 160)
        self.voice_table.verticalHeader().setVisible(False)
        self.voice_table.setAlternatingRowColors(True)
        self.voice_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.voice_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.voice_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.voice_table.setMinimumHeight(260)
        self.voice_table.doubleClicked.connect(lambda _: self.use_selected_voice())
        lib.add(self.voice_table)
        self.voice_empty = label("📭 Chưa có giọng nào. Clone giọng mới ở bên trái, thiết kế giọng ở trang 🌍 OmniVoice, "
                                 "hoặc bấm ☁ Duyệt giọng Inworld.",
                                 role="hint", wrap=True)
        lib.add(self.voice_empty)
        r1 = QHBoxLayout()
        r1.addWidget(button("🗣  Dùng giọng này", variant="blue", slot=self.use_selected_voice,
                            tip="Chọn giọng này và chuyển sang trang Đọc văn bản (hoặc nháy đúp vào dòng)"))
        r1.addWidget(button("▶  Nghe thử", tint="cyan", slot=self.preview_selected_voice,
                            tip="Đọc một câu mẫu bằng giọng đang chọn"))
        r1.addWidget(button("✏  Đổi tên", tint="amber", slot=self.rename_selected_voice))
        r1.addWidget(button("📋  Sao chép ID", tint="violet", slot=self.copy_selected_voice_id))
        r1.addStretch()
        lib.add(r1)
        r2 = QHBoxLayout()
        r2.addWidget(button("➕  Thêm Voice ID", tint="blue", slot=self.add_voice_manual,
                            tip="Thêm Voice ID đã có sẵn (tạo trên web hoặc máy khác)"))
        r2.addWidget(button("☁  Duyệt giọng Inworld", tint="teal", slot=lambda: self.import_voices("Inworld", kind="Tất cả"),
                            tip="Xem toàn bộ giọng Inworld (của bạn + hệ thống): lọc, nghe thử, dùng ngay"))
        r2.addWidget(button("🔄  Đồng bộ Inworld", tint="cyan", slot=lambda: self.sync_inworld_voices(silent=False),
                            tip="Thêm vào thư viện mọi giọng bạn đã clone/tạo trên Inworld mà app chưa có"))
        r2.addStretch()
        lib.add(r2)
        r3 = QHBoxLayout()
        r3.addWidget(button("🎨  Thiết kế giọng OmniVoice", tint="violet", slot=lambda: self.go(PAGE_OMNI),
                            tip="Tạo giọng mới không cần file mẫu: chọn giới tính, độ tuổi, cao độ… (miễn phí)"))
        r3.addStretch()
        r3.addWidget(button("🗑  Xóa", tint="red", slot=self.remove_selected_voice,
                            tip="Xóa khỏi thư viện trong app. Giọng Inworld vẫn còn trên tài khoản; "
                                "giọng OmniVoice bị xóa hẳn khỏi máy"))
        lib.add(r3)
        row.add(lib, 1)
        lay.addWidget(row, 1)
        self.clone_provider.set_value(self.config.get("last_provider", "Inworld"))
        self._clone_provider_changed(self.clone_provider.value())
        return page

    # ---------------------------------------------------------------- tts
    def _page_tts(self):
        page, lay, _ = self._page("🗣", "Đọc văn bản",
                                  "Nhập hoặc dán nội dung, chọn giọng rồi bấm Tạo giọng đọc. Văn bản dài được tự chia đoạn và ghép lại.",
                                  "blue")
        cols = ResponsiveRow(860)
        self.responsive.append(cols)

        # ---- left: text
        text_card = Card("Nội dung cần đọc", "cyan")
        tools = QHBoxLayout()
        tools.addWidget(button("⏸ Chèn nghỉ", size="small", tint="violet", slot=lambda: self._insert_text("[pause 1s] "),
                               tip="Chèn khoảng nghỉ đúng 1 giây vào vị trí con trỏ — sửa số tuỳ ý: [pause 0.5s], [pause 2s].\n"
                                   "Đọc chậm / nhanh một đoạn: [slow]…[/slow], [fast]…[/fast]. Dùng được với mọi giọng, cả trong Excel."))
        tools.addWidget(button("📋 Dán", size="small", tint="cyan", slot=self._paste_text))
        tools.addWidget(button("📄 Mở .txt", size="small", tint="teal", slot=self._open_txt))
        tools.addWidget(button("🧹 Xóa hết", size="small", tint="red", slot=lambda: self.tts_text.clear()))
        text_card.head.addLayout(tools)
        self.tts_text = QTextEdit()
        self.tts_text.setAcceptRichText(False)
        self.tts_text.setPlaceholderText("✍  Nhập hoặc dán văn bản vào đây…\n\nVí dụ: Xin chào các bạn, chào mừng đến với kênh của mình!")
        self.tts_text.setMinimumHeight(120)
        f = self.tts_text.font()
        f.setPointSize(11)
        self.tts_text.setFont(f)
        self.tts_text.textChanged.connect(self._update_counter)
        text_card.add(self.tts_text)
        self.tts_counter = label("", role="hint")
        text_card.add(self.tts_counter)
        ar = QHBoxLayout()
        ar.setSpacing(8)
        self.tts_generate = button("🔊   Tạo giọng đọc", variant="blue", size="big", slot=self.start_tts, min_w=220)
        self.tts_stop = button("⏹ Dừng", variant="red", size="big", slot=self.stop_tts)
        self.tts_stop.setEnabled(False)
        self.tts_open_file = button("▶ Mở file", tint="green", slot=self._open_last_output,
                                    tip="Mở file vừa tạo bằng trình phát mặc định")
        self.tts_open_file.setEnabled(False)
        ar.addWidget(self.tts_generate)
        ar.addWidget(self.tts_stop)
        ar.addStretch()
        ar.addWidget(self.tts_open_file)
        ar.addWidget(button("📂 Thư mục", tint="amber", slot=lambda: self.open_folder(self.tts_output_dir.text())))
        text_card.add(ar)
        self.tts_progress = QProgressBar()
        self.tts_progress.setValue(0)
        text_card.add(self.tts_progress)
        self.tts_result = label("", role="hint", wrap=True)
        self.tts_result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text_card.add(self.tts_result)
        cols.add(text_card, 1)

        # ---- right: settings + actions
        right = QVBoxLayout()
        right.setSpacing(12)
        top = Card("Giọng & thông số", "blue")
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.tts_voice = QComboBox()
        self.tts_voice.currentIndexChanged.connect(lambda _: (self._voice_changed(
            self.tts_voice, self.tts_model, self.tts_speed, self.tts_voice_info), self._update_counter()))
        self.tts_model = QComboBox()
        self.tts_model.setEditable(True)
        self.tts_speed = QDoubleSpinBox()
        self.tts_speed.setDecimals(2)
        self.tts_speed.setSingleStep(0.05)
        self.tts_speed.setSuffix(" ×")
        self.tts_speed.setValue(1.0)
        self.tts_voice_info = label("", role="hint", wrap=True)
        g.addWidget(label("🎤 Giọng", role="field"), 0, 0)
        g.addLayout(self._voice_row(self.tts_voice), 0, 1)
        g.addWidget(label("🧠 Model", role="field"), 1, 0)
        g.addWidget(self.tts_model, 1, 1)
        g.addWidget(label("⚡ Tốc độ", role="field"), 2, 0)
        g.addWidget(self.tts_speed, 2, 1)
        g.addWidget(self.tts_voice_info, 3, 0, 1, 2)
        g.setColumnStretch(1, 1)
        top.add(g)
        top.add(self._iw_options_box("tts", self.tts_model))
        top.add(self._ov_options_box("tts"))
        self.tts_usage = label("", role="hint", wrap=True)
        top.add(self.tts_usage)
        right.addWidget(top)

        out = Card("Xuất file", "green")
        og = QGridLayout()
        og.setHorizontalSpacing(10)
        og.setVerticalSpacing(8)
        self.tts_output_dir = QLineEdit()
        self.tts_filename = QLineEdit()
        self.tts_filename.setPlaceholderText("Trống = tự đặt theo giờ")
        self.tts_format = ChoiceRow(FORMAT_OPTIONS)
        self.tts_format.changed.connect(self._format_changed)
        og.addWidget(label("📁 Thư mục", role="field"), 0, 0)
        dr = QHBoxLayout()
        dr.addWidget(self.tts_output_dir, 1)
        dr.addWidget(button("📂", tint="green", tip="Chọn thư mục lưu",
                            slot=lambda: self._pick_folder(self.tts_output_dir)))
        og.addLayout(dr, 0, 1)
        og.addWidget(label("🏷 Tên file", role="field"), 1, 0)
        og.addWidget(self.tts_filename, 1, 1)
        og.addWidget(label("💾 Định dạng", role="field"), 2, 0)
        og.addWidget(self.tts_format, 2, 1)
        og.addWidget(button("🎬 Ảnh nền, khung hình video…", size="small", tint="pink",
                            slot=lambda: self.go(PAGE_VIDEO)), 3, 1)
        self.tts_timings = self._timings_box(short=True)
        og.addWidget(self.tts_timings, 4, 1)
        self.tts_loudness = self._loudness_combo()
        og.addWidget(label("🎚 Âm lượng", role="field"), 5, 0)
        og.addWidget(self.tts_loudness, 5, 1)
        og.addWidget(self._dictionary_button(), 6, 1)
        og.setColumnStretch(1, 1)
        out.add(og)
        right.addWidget(out)

        right.addStretch()
        rw = QWidget()
        rw.setLayout(right)
        right.setContentsMargins(0, 0, 0, 0)
        cols.add(rw, 0, 430)
        lay.addWidget(cols, 1)
        self._update_counter()
        return page

    # ---------------------------------------------------------------- batch
    def _page_batch(self):
        page, lay, _ = self._page("📊", "Hàng loạt từ Excel",
                                  "Mỗi dòng Excel → 1 file giọng đọc (MP3/MP4). Có thể gộp tất cả thành 1 file.",
                                  "green")
        row = ResponsiveRow(940)
        self.responsive.append(row)

        src = Card("Nguồn Excel", "green")
        sg = QGridLayout()
        sg.setHorizontalSpacing(10)
        sg.setVerticalSpacing(8)
        self.batch_file = QLineEdit()
        self.batch_file.setReadOnly(True)
        self.batch_file.setPlaceholderText("Chưa chọn file .xlsx")
        self.batch_sheet = QComboBox()
        self.batch_sheet.currentTextChanged.connect(self._batch_sheet_changed)
        self.batch_text_col = QComboBox()
        self.batch_name_col = QComboBox()
        self.batch_voice_col = QComboBox()
        self.batch_speed_col = QComboBox()
        self.batch_voice_col.setToolTip("Mỗi dòng một giọng: ghi tên giọng đúng như trong Thư viện giọng (hoặc Voice ID).\n"
                                        "Ô trống = dùng giọng chọn ở bên phải.")
        self.batch_speed_col.setToolTip("Mỗi dòng một tốc độ, ví dụ 0.9 hoặc 110%. Ô trống = tốc độ chọn ở bên phải.")
        for c in (self.batch_text_col, self.batch_name_col, self.batch_voice_col, self.batch_speed_col):
            c.setMinimumContentsLength(8)
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.currentIndexChanged.connect(lambda _: self._batch_load_tasks())
        sg.addWidget(label("📄 File", role="field"), 0, 0)
        sg.addWidget(self.batch_file, 0, 1)
        sg.addWidget(button("📂 Chọn", tint="green", slot=self.select_batch_file), 0, 2)
        sg.addWidget(label("📑 Sheet", role="field"), 1, 0)
        sg.addWidget(self.batch_sheet, 1, 1, 1, 2)
        sg.addWidget(label("📝 Cột nội dung", role="field"), 2, 0)
        sg.addWidget(self.batch_text_col, 2, 1, 1, 2)
        sg.addWidget(label("🏷 Cột tên file", role="field"), 3, 0)
        sg.addWidget(self.batch_name_col, 3, 1, 1, 2)
        vr = QHBoxLayout()
        vr.setSpacing(8)
        vr.addWidget(self.batch_voice_col, 3)
        vr.addWidget(label("⚡ Tốc độ", role="field"))
        vr.addWidget(self.batch_speed_col, 2)
        sg.addWidget(label("🎤 Cột giọng", role="field"), 4, 0)
        sg.addLayout(vr, 4, 1, 1, 2)
        self.batch_rows = QLineEdit()
        self.batch_rows.setPlaceholderText("Trống = chạy tất cả  •  ví dụ: 1-10, 15, 20-25, 40-")
        self.batch_rows.setToolTip("Chỉ chạy các dòng có số thứ tự (cột STT trong bảng bên dưới) này.\n"
                                   "Dùng dấu phẩy để tách, dấu gạch ngang cho khoảng; “40-” = từ 40 đến hết.")
        self.batch_rows.textChanged.connect(lambda _: self._apply_row_selection())
        sg.addWidget(label("🔢 Chỉ chạy STT", role="field"), 5, 0)
        sg.addWidget(self.batch_rows, 5, 1)
        sg.addWidget(button("✖", size="small", tip="Xóa, chạy tất cả", slot=lambda: self.batch_rows.clear()), 5, 2)
        self.batch_rows_hint = label("", role="hint", wrap=True)
        self.batch_rows_hint.hide()
        sg.addWidget(self.batch_rows_hint, 6, 1, 1, 2)
        sg.setColumnStretch(1, 1)
        src.add(sg)
        br = QHBoxLayout()
        br.addWidget(button("📥 Tạo file Excel mẫu", size="small", tint="teal", slot=self.create_sample_excel))
        br.addWidget(button("🔄 Tải lại", size="small", tint="blue", slot=self._reload_batch_file))
        br.addWidget(button("📗 Mở Excel", size="small", tint="green",
                            slot=lambda: self.open_path(self.batch_path)))
        br.addStretch()
        src.add(br)
        src.body.addStretch()
        row.add(src, 1)

        cfg = Card("Giọng & xuất file", "orange")
        cg = QGridLayout()
        cg.setHorizontalSpacing(10)
        cg.setVerticalSpacing(8)
        self.batch_voice = QComboBox()
        self.batch_model = QComboBox()
        self.batch_model.setEditable(True)
        self.batch_speed = QDoubleSpinBox()
        self.batch_speed.setDecimals(2)
        self.batch_speed.setSingleStep(0.05)
        self.batch_speed.setSuffix(" ×")
        self.batch_voice_info = label("", role="hint")
        self.batch_voice.currentIndexChanged.connect(lambda _: self._voice_changed(
            self.batch_voice, self.batch_model, self.batch_speed, self.batch_voice_info))
        self.batch_output_dir = QLineEdit()
        self.batch_format = ChoiceRow(FORMAT_OPTIONS)
        self.batch_format.changed.connect(self._format_changed)
        self.batch_threads = QSpinBox()
        self.batch_threads.setRange(1, 6)
        self.batch_threads.setSuffix(" luồng")
        self.batch_threads.setToolTip("Số dòng xử lý cùng lúc. 2–3 là an toàn; quá cao dễ bị giới hạn tốc độ API.\n"
                                      "Giọng OmniVoice: máy chỉ đọc được từng dòng một, nhiều luồng không nhanh hơn.")
        self.batch_skip = QCheckBox("Bỏ qua dòng đã có file")
        self.batch_skip.setToolTip("Chạy tiếp từ chỗ dừng: dòng nào đã có file đầu ra sẽ không tạo lại (không tốn phí).\n"
                                   "Dòng đã sửa chữ hoặc đổi giọng: xem ô “Đọc lại dòng đã sửa” ở thẻ Chất lượng.")
        self.batch_merge = QCheckBox("Gộp tất cả thành 1 file (thêm file _GOP)")
        self.batch_merge.setToolTip("Ngoài từng file riêng, tạo thêm 1 file gộp theo thứ tự dòng.")
        cg.addWidget(label("🎤 Giọng", role="field"), 0, 0)
        cg.addLayout(self._voice_row(self.batch_voice), 0, 1, 1, 3)
        cg.addWidget(label("🧠 Model", role="field"), 1, 0)
        cg.addWidget(self.batch_model, 1, 1)
        cg.addWidget(label("⚡ Tốc độ", role="field"), 1, 2)
        cg.addWidget(self.batch_speed, 1, 3)
        cg.addWidget(label("📁 Thư mục", role="field"), 2, 0)
        cg.addWidget(self.batch_output_dir, 2, 1, 1, 2)
        cg.addWidget(button("📂", tint="orange", slot=lambda: self._pick_folder(self.batch_output_dir),
                            tip="Chọn thư mục lưu"), 2, 3)
        cg.addWidget(label("💾 Định dạng", role="field"), 3, 0)
        cg.addWidget(self.batch_format, 3, 1, 1, 3)
        opts = QHBoxLayout()
        opts.addWidget(self.batch_threads)
        opts.addSpacing(10)
        opts.addWidget(self.batch_skip)
        opts.addStretch()
        cg.addWidget(label("🛠 Tùy chọn", role="field"), 4, 0)
        cg.addLayout(opts, 4, 1, 1, 3)
        cg.addWidget(self.batch_merge, 5, 1, 1, 3)
        self.batch_timings = self._timings_box()
        cg.addWidget(self.batch_timings, 6, 1, 1, 3)
        cg.setColumnStretch(1, 1)
        cfg.add(cg)
        cfg.add(self._iw_options_box("batch", self.batch_model))
        cfg.add(self._ov_options_box("batch"))
        cfg.body.addStretch()
        row.add(cfg, 1)
        lay.addWidget(row)
        lay.addWidget(self._quality_card())
        lay.addWidget(self._queue_card())

        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.tile_total = StatTile("Tổng dòng", "blue", "📋")
        self.tile_ok = StatTile("Thành công", "green", "✅")
        self.tile_err = StatTile("Lỗi", "red", "❌")
        self.tile_skip = StatTile("Bỏ qua", "amber", "⏭")
        self.tile_chars = StatTile("Tổng ký tự", "violet", "🔤")
        for t in (self.tile_total, self.tile_ok, self.tile_err, self.tile_skip, self.tile_chars):
            tiles.addWidget(t)
        lay.addLayout(tiles)

        run = QHBoxLayout()
        run.setSpacing(10)
        self.batch_run = button("🚀   Chạy hàng loạt", variant="green", size="big", slot=self.start_batch, min_w=190)
        self.batch_stop = button("⏹  Dừng", variant="red", size="big", slot=self.stop_batch)
        self.batch_stop.setEnabled(False)
        self.batch_retry = button("🔁  Chạy lại dòng lỗi", tint="orange", slot=lambda: self.start_batch(only_failed=True),
                                  tip="Chỉ chạy lại các dòng bị lỗi hoặc đã dừng")
        self.batch_retry.setEnabled(False)
        run.addWidget(self.batch_run)
        run.addWidget(self.batch_stop)
        run.addWidget(self.batch_retry)
        run.addStretch()
        run.addWidget(button("📂  Thư mục", tint="amber", slot=lambda: self.open_folder(self.batch_output_dir.text()),
                             tip="Mở thư mục chứa file đã tạo"))
        lay.addLayout(run)
        self.batch_progress = QProgressBar()
        self.batch_progress.setProperty("accent", "green")
        self.batch_progress.setValue(0)
        lay.addWidget(self.batch_progress)
        self.batch_status = label("Chưa chạy.", role="hint")
        lay.addWidget(self.batch_status)
        again = QHBoxLayout()
        again.setSpacing(8)
        self.batch_again = button("🎲 Đọc lại dòng chọn", size="small", tint="violet", slot=self.reread_selected,
                                  tip="Chọn một hay nhiều dòng trong bảng (giữ Ctrl/Shift) rồi bấm: tạo lại và ghi đè file cũ. "
                                      "OmniVoice/VoxCPM2 sẽ đọc ra một bản khác")
        self.batch_pick_notes = button("⚠ Chọn dòng cần nghe lại", size="small", tint="orange", slot=self.select_noted,
                                       tip="Chọn các dòng mà phần kiểm tra âm thanh thấy có điểm đáng ngờ")
        self.batch_play = button("▶ Nghe dòng chọn", size="small", tint="cyan", slot=self.play_selected,
                                 tip="Mở file của dòng đang chọn (hoặc nháy đúp vào dòng)")
        for b in (self.batch_again, self.batch_pick_notes, self.batch_play):
            b.setEnabled(False)
            again.addWidget(b)
        again.addStretch()
        lay.addLayout(again)

        self.batch_table = QTableWidget(0, 7)
        self.batch_table.setHorizontalHeaderLabels(["STT", "Dòng Excel", "Tên file", "Nội dung", "Ký tự", "Trạng thái",
                                                    "Giọng"])
        bh = self.batch_table.horizontalHeader()
        # no ResizeToContents here: Qt would measure the column again for every single cell written
        for c in range(7):
            bh.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
        bh.setSectionResizeMode(B_TEXT, QHeaderView.ResizeMode.Stretch)
        for c, width in ((B_STT, 56), (B_ROW, 92), (B_NAME, 150), (B_CHARS, 74), (B_STATUS, 270), (B_VOICE, 150)):
            self.batch_table.setColumnWidth(c, width)
        bh.moveSection(bh.visualIndex(B_VOICE), bh.visualIndex(B_TEXT))
        self.batch_table.setColumnHidden(B_VOICE, True)
        self.batch_table.itemSelectionChanged.connect(self._sync_row_buttons)
        self.batch_table.doubleClicked.connect(lambda _: self.play_selected())
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.setAlternatingRowColors(True)
        self.batch_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.batch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.batch_table.setMinimumHeight(240)
        self.batch_table.setWordWrap(False)
        lay.addWidget(self.batch_table, 1)
        return page

    def _quality_card(self) -> Card:
        card = Card("🎚  Chất lượng & kiểm tra", "teal")
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(8)
        self.batch_loudness = self._loudness_combo()
        r = QHBoxLayout()
        r.setSpacing(8)
        r.addWidget(label("🎚 Cân âm lượng", role="field"))
        r.addWidget(self.batch_loudness)
        r.addSpacing(6)
        r.addWidget(self._dictionary_button())
        r.addStretch()
        card.add(r)
        self.batch_redo = self._shared_check(
            "redo_changed", "🔁 Đọc lại dòng đã sửa",
            "Khi bật “Bỏ qua dòng đã có file”: dòng nào bạn đã sửa chữ, đổi giọng, model, tốc độ hoặc cách phát âm thì vẫn "
            "được đọc lại; dòng không đổi thì bỏ qua.\nFile tạo bằng bản cũ hơn 3.4 không có dấu nhận biết nên vẫn được bỏ qua.")
        self.batch_check = self._shared_check(
            "check_audio", "🩺 Kiểm tra âm thanh",
            "Sau mỗi file, app tự tìm khoảng lặng dài, vỡ tiếng, file quá ngắn/dài so với văn bản, file to nhỏ khác "
            "thường — và đánh dấu dòng nên nghe lại. Không làm thay đổi file.")
        self.batch_words = self._shared_check(
            "check_words", "🔎 Whisper so lời đọc với văn bản",
            "Whisper nghe lại từng file và báo chỗ đọc thừa hoặc thiếu chữ. Chậm thêm vài giây mỗi file; cần đã cài bộ máy "
            "OmniVoice/VoxCPM2.\nGiọng OmniVoice/VoxCPM2 đang bật “⏱ Ghi mốc từng từ” thì phần này có sẵn, không tốn thêm "
            "thời gian. Chỉ là gợi ý: tên riêng và con số có thể bị báo nhầm.")
        self.batch_check.toggled.connect(self.batch_words.setEnabled)
        self.batch_words.setEnabled(self.batch_check.isChecked())
        g.addWidget(self.batch_redo, 0, 0)
        g.addWidget(self.batch_check, 0, 1)
        g.addWidget(self.batch_words, 0, 2)
        g.setColumnStretch(3, 1)
        card.add(g)
        return card

    def _queue_card(self) -> Card:
        """"Hàng chờ": several Excel files, each with its own settings and output folder, run one after another."""
        card = Card("📋  Hàng chờ nhiều file Excel", "blue",
                    "Chọn file + giọng + thư mục lưu ở trên rồi bấm ➕ — mỗi file giữ nguyên cài đặt lúc thêm "
                    "(sheet, cột, STT, giọng, model, tốc độ, tùy chọn giọng, định dạng, video, luồng, thư mục). "
                    "Lặp lại cho file khác, rồi bấm ▶ để chạy lần lượt. ⏹ Dừng sẽ dừng cả hàng chờ.")
        t = self.queue_table = QTableWidget(0, 7)
        t.setHorizontalHeaderLabels(["#", "File Excel", "Giọng", "Dòng", "Định dạng", "Lưu vào", "Trạng thái"])
        h = t.horizontalHeader()
        for c in (0, 2, 3, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        for c in (1, 5):                                     # file and folder share the free width
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        t.setColumnWidth(6, 170)
        t.verticalHeader().setVisible(False)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setWordWrap(False)
        t.setMinimumHeight(120)
        t.setMaximumHeight(200)
        t.itemSelectionChanged.connect(self._sync_queue_buttons)
        card.add(t)
        r1 = QHBoxLayout()
        self.queue_add_btn = button("➕  Thêm vào hàng chờ", tint="green", slot=self.queue_add,
                                    tip="Thêm file Excel đang chọn cùng toàn bộ cài đặt ở trên")
        self.queue_run_btn = button("▶  Chạy hàng chờ", variant="blue", slot=self.run_queue)
        r1.addWidget(self.queue_add_btn)
        r1.addWidget(self.queue_run_btn)
        r1.addStretch()
        card.add(r1)
        r2 = QHBoxLayout()
        self.queue_up_btn = button("⬆", size="small", tint="blue", tip="Lên trên", slot=lambda: self.queue_move(-1))
        self.queue_down_btn = button("⬇", size="small", tint="blue", tip="Xuống dưới", slot=lambda: self.queue_move(1))
        self.queue_open_btn = button("📂 Mở thư mục", size="small", tint="amber", slot=self.queue_open_folder)
        self.queue_del_btn = button("🗑 Xoá mục", size="small", tint="red", slot=self.queue_remove)
        self.queue_clear_btn = button("🧹 Xoá hết", size="small", tint="red", slot=self.queue_clear)
        for b in (self.queue_up_btn, self.queue_down_btn, self.queue_open_btn, self.queue_del_btn, self.queue_clear_btn):
            r2.addWidget(b)
        r2.addStretch()
        card.add(r2)
        self._sync_queue_buttons()
        return card

    # ---------------------------------------------------------------- video
    def _page_video(self):
        page, lay, _ = self._page("🎬", "Video MP4",
                                  "Thiết lập khung hình cho video: ảnh nền tĩnh (hoặc màu nền) + giọng đọc. "
                                  "Áp dụng khi chọn định dạng MP4 hoặc Cả hai.",
                                  "pink")
        row = ResponsiveRow(900)
        self.responsive.append(row)
        left = QVBoxLayout()
        left.setSpacing(12)

        img = Card("Ảnh nền", "pink")
        ir = QHBoxLayout()
        self.video_image = QLineEdit()
        self.video_image.setPlaceholderText("Không dùng ảnh (chỉ màu nền)")
        self.video_image.setReadOnly(True)
        ir.addWidget(self.video_image, 1)
        ir.addWidget(button("🖼 Chọn ảnh", tint="pink", slot=self._pick_video_image))
        ir.addWidget(button("✖", tint="red", tip="Bỏ ảnh nền", slot=lambda: self._set_video_image("")))
        img.add(ir)
        img.add(label("Ảnh được co giãn giữ đúng tỉ lệ, phần thừa tô bằng màu nền. Hỗ trợ JPG, PNG, WEBP, BMP.",
                      role="hint", wrap=True))
        left.addWidget(img)

        frame = Card("Khung hình & màu nền", "violet")
        fg = QGridLayout()
        fg.setHorizontalSpacing(10)
        fg.setVerticalSpacing(8)
        self.video_size = QComboBox()
        self.video_size.addItems(list(VIDEO_SIZES))
        self.video_size.currentTextChanged.connect(self._video_size_changed)
        self.video_color_btn = button("", tint="violet", slot=self._pick_video_color)
        self.video_color = "#101828"
        fg.addWidget(label("📐 Kích thước", role="field"), 0, 0)
        fg.addWidget(self.video_size, 0, 1)
        fg.addWidget(label("🎨 Màu nền", role="field"), 1, 0)
        fg.addWidget(self.video_color_btn, 1, 1)
        fg.setColumnStretch(1, 1)
        frame.add(fg)
        left.addWidget(frame)

        ff = Card("Bộ xử lý video (ffmpeg)", "cyan")
        self.ffmpeg_label = label("", role="hint", wrap=True)
        ff.add(self.ffmpeg_label)
        fr = QHBoxLayout()
        fr.addWidget(button("🔍 Kiểm tra lại", tint="cyan", slot=self._refresh_chips))
        self.video_test_btn = button("🎞 Tạo video thử 3 giây", tint="green", slot=self.make_test_video)
        fr.addWidget(self.video_test_btn)
        fr.addStretch()
        ff.add(fr)
        left.addWidget(ff)
        left.addStretch()
        lw = QWidget()
        lw.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        row.add(lw, 0, 430)

        prev = Card("Xem trước khung hình", "blue")
        self.video_preview = QLabel()
        self.video_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_preview.setMinimumSize(420, 300)
        self.video_preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        prev.add(self.video_preview)
        self.video_preview_info = label("", role="hint")
        self.video_preview_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prev.add(self.video_preview_info)
        row.add(prev, 1)
        lay.addWidget(row, 1)
        return page

    # ---------------------------------------------------------------- settings
    def _key_row(self, edit: QLineEdit):
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        r = QHBoxLayout()
        r.addWidget(edit, 1)
        eye = button("👁", size="small", tip="Hiện / ẩn key")
        eye.setCheckable(True)
        eye.toggled.connect(lambda on: edit.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        r.addWidget(eye)
        return r

    def _page_settings(self):
        page, lay, _ = self._page("⚙", "Cài đặt API",
                                  "API key Inworld (cất trong Windows Credential Manager, không ghi ra file), "
                                  "bộ máy OmniVoice miễn phí và kiểu giao diện.",
                                  "amber")
        row = ResponsiveRow(820)
        self.responsive.append(row)

        iw = Card("🌊  Inworld", "teal", "Clone 5–30 giây mẫu • 200+ ngôn ngữ • tốc độ 0.5–1.5×")
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.iw_key = QLineEdit()
        self.iw_key.setPlaceholderText("Dán Base64 API key (Basic) từ Inworld Portal")
        self.iw_base = QLineEdit()
        g.addWidget(label("🔑 API key", role="field"), 0, 0)
        g.addLayout(self._key_row(self.iw_key), 0, 1)
        g.addWidget(label("🌐 Base URL", role="field"), 1, 0)
        g.addWidget(self.iw_base, 1, 1)
        g.setColumnStretch(1, 1)
        iw.add(g)
        r = QHBoxLayout()
        self.iw_test = button("🔌 Kiểm tra kết nối", tint="teal", slot=lambda: self.test_connection("Inworld"))
        r.addWidget(self.iw_test)
        r.addWidget(button("🔗 Lấy API key", tint="blue",
                           slot=lambda: QDesktopServices.openUrl(QUrl("https://platform.inworld.ai/"))))
        r.addStretch()
        iw.add(r)
        self.iw_test_result = label("", role="hint", wrap=True)
        iw.add(self.iw_test_result)
        self.iw_auto_sync = QCheckBox("🔄  Tự đồng bộ giọng clone từ Inworld khi mở app")
        self.iw_auto_sync.setToolTip("Mỗi lần mở app, giọng bạn đã clone/tạo trên Inworld mà app chưa có "
                                     "sẽ tự được thêm vào thư viện.")
        self.iw_auto_sync.toggled.connect(lambda on: setattr(self, "config", self.config_store.save({"inworld_auto_sync": on})))
        iw.add(self.iw_auto_sync)
        iw.body.addStretch()
        row.add(iw, 1)

        ov = Card("🌍  OmniVoice  •  💎 VoxCPM2", "violet", "Miễn phí, chạy trên máy của bạn, không cần API key. OmniVoice: 600+ ngôn "
                  "ngữ, phi thương mại. VoxCPM2: 30 ngôn ngữ, 48 kHz, dùng thương mại được.")
        self.ov_settings_status = label("", role="hint", wrap=True)
        ov.add(self.ov_settings_status)
        orow = QHBoxLayout()
        orow.addWidget(button("🌍 Trang OmniVoice", tint="violet", slot=lambda: self.go(PAGE_OMNI),
                              tip="Cài bộ máy, thiết kế giọng, chỉnh thông số"))
        orow.addWidget(button("💎 Trang VoxCPM2", tint="cyan", slot=lambda: self.go(PAGE_VOX)))
        orow.addStretch()
        ov.add(orow)
        ov.body.addStretch()
        row.add(ov, 1)
        lay.addWidget(row)
        lay.addWidget(self._usage_link_card())

        look = Card("🎨  Giao diện", "blue", "Đổi kiểu hiển thị của cả ứng dụng — mọi tính năng giữ nguyên. "
                                              "Nút Sáng/Tối nằm ở góc trên bên phải.")
        self.ui_style = ChoiceRow(UI_STYLES)
        self.ui_style.set_value(self._ui_style())
        self.ui_style.changed.connect(self._ui_changed)
        look.add(self.ui_style)
        self.ui_theme = ChoiceRow([(k, v[0], "blue") for k, v in YOUWEE_THEMES.items()])
        self.ui_theme.set_value(self._ui_theme())
        self.ui_theme.changed.connect(self._ui_changed)
        self.ui_theme.setToolTip("Màu nhấn của kiểu Youwee")
        look.add(self.ui_theme)
        lay.addWidget(look)

        bottom = Card("Lưu & dữ liệu", "amber")
        br = QHBoxLayout()
        br.addWidget(button("💾   Lưu cài đặt", variant="amber", size="big", slot=self.save_settings, min_w=200))
        br.addWidget(button("📁  Mở thư mục dữ liệu", tint="blue", slot=lambda: self.open_folder(str(APP_DIR))))
        br.addWidget(button("📝  Mở file log", tint="violet", slot=lambda: self.open_path(str(LOG_PATH))))
        br.addStretch()
        bottom.add(br)
        bottom.add(label("🔒 API key lưu trong Windows Credential Manager (keyring). Danh sách giọng và cài đặt lưu ở "
                         f"{APP_DIR}. Có thể đặt biến môi trường INWORLD_API_KEY thay cho việc nhập tay.",
                         role="hint", wrap=True))
        lay.addWidget(bottom)
        lay.addStretch()
        return page

    def _usage_link_card(self):
        card = Card("💳  Gói & mức dùng Inworld", "violet",
                    "Số dư, biểu đồ ký tự theo model và nút đồng bộ với trang Billing/Usage của Inworld "
                    "nằm ở trang 📈 Mức dùng.")
        r = QHBoxLayout()
        r.addWidget(button("📈  Mở trang Mức dùng", tint="violet", slot=lambda: self.go(PAGE_USAGE)))
        r.addStretch()
        card.add(r)
        return card

    # ================================================================ appearance
    def _ui_style(self) -> str:
        return "youwee" if self.config.get("ui_style") == "youwee" else "classic"

    def _ui_theme(self) -> str:
        t = self.config.get("ui_theme")
        return t if t in YOUWEE_THEMES else "ocean"

    def _ui_changed(self, _v=None):
        self.config = self.config_store.save({"ui_style": self.ui_style.value(), "ui_theme": self.ui_theme.value()})
        self.apply_theme(self.mode)

    # ================================================================ OmniVoice page
    def _page_omni(self):
        page, lay, head = self._page(
            "🌍", "OmniVoice — miễn phí, chạy trên máy",
            "Model mã nguồn mở của k2-fsa: 600+ ngôn ngữ, clone giọng, thiết kế giọng không cần mẫu. Cài bộ máy một "
            "lần (vài GB), sau đó đọc bao nhiêu cũng không tốn phí.\n⚠ " + LICENSE_NOTE["OmniVoice"]
            + " Kênh có kiếm tiền nên dùng 💎 VoxCPM2 hoặc Inworld.", "violet")
        head.addWidget(button("🔗 Dự án OmniVoice", tint="blue", slot=lambda: QDesktopServices.openUrl(QUrl(OMNI_URL))))
        row = ResponsiveRow(1000)
        self.responsive.append(row)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)

        # ---- engine
        eng = Card("🧩  Bộ máy", "violet")
        self.omni_status = label("", role="cardTitle")
        self.omni_status.setWordWrap(True)
        eng.add(self.omni_status)
        self.omni_detail = label("", role="hint", wrap=True)
        self.omni_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        eng.add(self.omni_detail)
        hg = QGridLayout()
        hg.setHorizontalSpacing(10)
        self.omni_hardware = QComboBox()
        for code, text in omni.HARDWARE:
            self.omni_hardware.addItem(text, code)
        self.omni_hardware.setCurrentIndex(max(0, self.omni_hardware.findData(self.config.get("ov_hardware", "auto"))))
        self.omni_hardware.setToolTip("Tự động: có card NVIDIA thì cài bản GPU (nhanh hơn nhiều lần), không thì bản CPU.\n"
                                      "Máy Mac chip Apple luôn dùng GPU của máy.")
        self.omni_hardware.currentIndexChanged.connect(
            lambda _: setattr(self, "config", self.config_store.save({"ov_hardware": self.omni_hardware.currentData()})))
        hg.addWidget(label("💻 Phần cứng", role="field"), 0, 0)
        hg.addWidget(self.omni_hardware, 0, 1)
        hg.setColumnStretch(1, 1)
        eng.add(hg)
        self.omni_install_btn = button("⬇   Cài đặt bộ máy", variant="violet", size="big", slot=self.omni_install)
        eng.add(self.omni_install_btn)
        self.omni_progress = QProgressBar()
        self.omni_progress.hide()
        eng.add(self.omni_progress)
        er = QHBoxLayout()
        self.omni_load_btn = button("🔥 Nạp model", tint="green", slot=self.omni_load,
                                    tip="Khởi động bộ máy và nạp model sẵn (lần đầu sẽ tải model về máy) để lần đọc đầu tiên không phải chờ")
        self.omni_stop_btn = button("⏹ Tắt bộ máy", tint="amber", slot=self.omni_stop,
                                    tip="Giải phóng RAM/VRAM. Bộ máy tự bật lại khi cần")
        self.omni_remove_btn = button("🗑 Gỡ", tint="red", slot=self.omni_uninstall,
                                      tip="Xóa bộ máy và model đã tải để lấy lại dung lượng. Giọng đã lưu được giữ lại")
        for b in (self.omni_load_btn, self.omni_stop_btn):
            er.addWidget(b)
        er.addStretch()
        er.addWidget(self.omni_remove_btn)
        eng.add(er)
        left.addWidget(eng)

        # ---- generation settings (same names as OmniVoice's generate())
        gen = Card("🎛  Thông số tạo giọng", "blue", "Áp dụng cho mọi lần đọc bằng giọng OmniVoice. Tốc độ đọc chỉnh ở trang "
                                                     "Đọc văn bản / Hàng loạt.")
        gg = QGridLayout()
        gg.setHorizontalSpacing(10)
        gg.setVerticalSpacing(8)
        spec = [
            # key, label, kind, (min, max, step, decimals), tooltip
            ("num_step", "Số bước", "int", (4, 64, 1, 0),
             "Số bước giải mã (mặc định 32). 16 = nhanh gấp đôi, chất lượng giảm nhẹ; 64 = chậm, chi tiết hơn."),
            ("guidance_scale", "CFG", "float", (0.0, 4.0, 0.1, 1),
             "Guidance scale (mặc định 2.0): cao hơn = bám sát văn bản/giọng mẫu hơn, quá cao dễ cứng."),
            ("duration", "Thời lượng (s)", "float", (0.0, 3600.0, 0.5, 1),
             "Ép audio dài đúng số giây này (0 = tắt, dùng Tốc độ). Khi bật, Tốc độ bị bỏ qua và áp cho từng file."),
            ("t_shift", "t_shift", "float", (0.01, 1.0, 0.01, 2), "Dịch lịch nhiễu (mặc định 0.1); nhỏ = nhấn các bước đầu."),
            ("position_temperature", "Nhiệt vị trí", "float", (0.0, 20.0, 0.5, 1),
             "position_temperature (mặc định 5.0): 0 = cố định, cao = ngẫu nhiên hơn khi chọn vị trí giải mã."),
            ("class_temperature", "Nhiệt token", "float", (0.0, 2.0, 0.05, 2),
             "class_temperature (mặc định 0 = cố định): cao hơn = giọng biến hoá, kém ổn định hơn."),
            ("layer_penalty_factor", "Phạt lớp", "float", (0.0, 20.0, 0.5, 1),
             "layer_penalty_factor (mặc định 5.0): ưu tiên giải mã các lớp codebook thấp trước."),
            ("audio_chunk_duration", "Mỗi đoạn (s)", "float", (5.0, 60.0, 1.0, 0),
             "audio_chunk_duration (mặc định 15): văn bản dài được chia thành các đoạn khoảng chừng này giây. "
             "Giảm nếu thiếu VRAM."),
            ("audio_chunk_threshold", "Chia từ (s)", "float", (5.0, 600.0, 5.0, 0),
             "audio_chunk_threshold (mặc định 30): chỉ chia đoạn khi audio ước tính dài hơn ngưỡng này."),
            ("pad_duration", "Đệm lặng (s)", "float", (0.0, 2.0, 0.05, 2),
             "pad_duration (mặc định 0.1): khoảng lặng thêm vào đầu và cuối."),
            ("fade_duration", "Fade (s)", "float", (0.0, 2.0, 0.05, 2), "fade_duration (mặc định 0.1): làm mềm đầu/cuối audio."),
        ]
        for i, (key, text, kind, (lo, hi, step, dec), tip) in enumerate(spec):
            w = QSpinBox() if kind == "int" else QDoubleSpinBox()
            w.setRange(lo, hi)
            w.setSingleStep(step)
            if kind != "int":
                w.setDecimals(dec)
            w.setToolTip(tip)
            lb = label(text, role="field")
            lb.setToolTip(tip)
            gg.addWidget(lb, i // 2, (i % 2) * 2)
            gg.addWidget(w, i // 2, (i % 2) * 2 + 1)
            self.ov_fields[key] = w
        seed = self._seed_box()
        gg.addWidget(label("🎲 Seed", role="field"), len(spec) // 2 + 1, 0)
        gg.addWidget(seed, len(spec) // 2 + 1, 1, 1, 3)
        self.ov_fields["seed"] = seed
        gg.setColumnStretch(1, 1)
        gg.setColumnStretch(3, 1)
        gen.add(gg)
        checks = [
            ("denoise", "🔇 Khử nhiễu (denoise)", "Thêm token <|denoise|> để giọng sạch hơn (mặc định bật)."),
            ("normalize_text", "🔢 Đọc số thành chữ", "normalize_text: 2345 → “hai nghìn ba trăm…”. Tiếng Việt và phần lớn "
                                                    "ngôn ngữ dùng num2words; tiếng Anh/Trung cần WeTextProcessing."),
            ("preprocess_prompt", "✂ Tự cắt lặng trong mẫu", "preprocess_prompt: bỏ khoảng lặng dài trong file mẫu khi clone, "
                                                            "thêm dấu câu cuối lời thoại (mặc định bật)."),
            ("postprocess_output", "🧹 Cắt lặng ở kết quả", "postprocess_output: bỏ khoảng lặng dài trong audio tạo ra "
                                                            "(mặc định bật). Tắt nếu cần đúng tuyệt đối Thời lượng."),
        ]
        cg = QGridLayout()
        cg.setHorizontalSpacing(10)
        for i, (key, text, tip) in enumerate(checks):
            c = QCheckBox(text)
            c.setToolTip(tip)
            cg.addWidget(c, i // 2, i % 2)
            self.ov_fields[key] = c
        gen.add(cg)
        gr = QHBoxLayout()
        gr.addWidget(button("↺ Về mặc định", size="small", tint="amber", slot=self._ov_reset))
        gr.addStretch()
        gen.add(gr)
        left.addWidget(gen)

        pau = self._pause_card(self.ov_fields, lambda: self._ov_reset(pause=True), "OmniVoice")
        left.addWidget(pau)
        left.addStretch()
        lw = QWidget()
        lw.setLayout(left)
        row.add(lw, 0, 470)

        # ---- voice design
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        des = Card("🎨  Thiết kế giọng (không cần file mẫu)", "pink",
                   "Chọn vài thuộc tính rồi bấm Tạo thử. Mỗi lần bấm ra một giọng khác nhau — ưng giọng nào thì Lưu, app "
                   "giữ đúng giọng đó để đọc hàng loạt. Để tất cả “Tự động” = model tự chọn giọng ngẫu nhiên (Auto Voice).")
        dg = QGridLayout()
        dg.setHorizontalSpacing(10)
        dg.setVerticalSpacing(8)
        self.design_combos: list[QComboBox] = []
        for i, (key, text, options) in enumerate(omni.DESIGN):
            c = QComboBox()
            c.addItem("Tự động", "")
            for value, vn in options:
                c.addItem(vn if key not in ("dialect",) else f"{vn} ({value})", value)
            if key == "accent":
                c.setToolTip("Chỉ có tác dụng khi văn bản là tiếng Anh.")
            if key == "dialect":
                c.setToolTip("Chỉ có tác dụng khi văn bản là tiếng Trung.")
            dg.addWidget(label(text, role="field"), i // 2 * 2, i % 2)
            dg.addWidget(c, i // 2 * 2 + 1, i % 2)
            self.design_combos.append(c)
        dg.setColumnStretch(0, 1)
        dg.setColumnStretch(1, 1)
        des.add(dg)
        lg = QGridLayout()
        lg.setHorizontalSpacing(10)
        lg.setVerticalSpacing(8)
        self.design_lang = QComboBox()
        for lbl, code in LANGUAGES["OmniVoice"]:
            self.design_lang.addItem(lbl, code)
        self.design_lang.setCurrentIndex(max(0, self.design_lang.findData("vi")))
        self.design_lang.currentIndexChanged.connect(lambda _: self._design_lang_changed())
        self.design_name = QLineEdit()
        self.design_name.setPlaceholderText("Tên giọng khi lưu, ví dụ: Nữ trẻ giọng cao")
        lg.addWidget(label("🌐 Ngôn ngữ", role="field"), 0, 0)
        lg.addWidget(self.design_lang, 0, 1)
        lg.addWidget(label("🏷 Tên giọng", role="field"), 1, 0)
        lg.addWidget(self.design_name, 1, 1)
        lg.setColumnStretch(1, 1)
        des.add(lg)
        des.add(label("Câu đọc thử (cũng là câu mẫu của giọng khi lưu)", role="muted"))
        self.design_text = QTextEdit()
        self.design_text.setAcceptRichText(False)
        self.design_text.setFixedHeight(70)
        self.design_text.setPlainText(DESIGN_TEXT["vi"])
        des.add(self.design_text)
        dr = QHBoxLayout()
        dr.setSpacing(8)
        self.design_btn = button("▶   Tạo thử giọng", variant="pink", size="big", slot=self.design_preview, min_w=200)
        self.design_save_btn = button("💾 Lưu vào thư viện", tint="green", slot=self.design_save,
                                      tip="Lưu đúng giọng vừa nghe thành một giọng dùng lại được")
        self.design_play_btn = button("🔊 Nghe lại", tint="cyan", slot=lambda: self.open_path((self.design_last or {}).get("wav", "")))
        self.design_save_btn.setEnabled(False)
        self.design_play_btn.setEnabled(False)
        dr.addWidget(self.design_btn)
        dr.addWidget(self.design_save_btn)
        dr.addWidget(self.design_play_btn)
        dr.addStretch()
        des.add(dr)
        self.design_status = label("", role="hint", wrap=True)
        des.add(self.design_status)
        right.addWidget(des)

        tips = Card("📚  Mẹo viết văn bản cho OmniVoice", "cyan")
        tip_text = QLabel(
            "<b>Tiếng động:</b> chèn thẻ vào câu, ví dụ <code>[laughter] Bạn làm tôi bất ngờ quá.</code> "
            "Các thẻ: " + ", ".join(f"<code>{t}</code>" for t, _ in omni.NONVERBAL_TAGS) + ".<br>"
            "<b>Sửa phát âm tiếng Anh:</b> viết âm CMU in hoa trong ngoặc vuông: "
            "<code>He plays the [B EY1 S] guitar.</code><br>"
            "<b>Sửa phát âm tiếng Trung:</b> viết pinyin in hoa kèm số thanh: <code>打ZHE2出售</code>.<br>"
            "<b>Clone tốt nhất</b> khi mẫu 3–10 giây, cùng ngôn ngữ với văn bản; khác ngôn ngữ thì giọng sẽ mang âm sắc "
            "của ngôn ngữ trong mẫu. Câu rất ngắn (1–2 giây) nên đọc bằng giọng đã lưu.<br><b>Mẫu phải kết thúc ở chỗ nghỉ</b>, không cắt giữa từ: nếu không, giọng sẽ đọc thêm tiếng cuối mẫu ở đầu mỗi câu (app tự cắt về chỗ nghỉ khi clone).")
        tip_text.setWordWrap(True)
        tip_text.setTextFormat(Qt.TextFormat.RichText)
        tip_text.setProperty("role", "hint")
        tip_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        tips.add(tip_text)
        right.addWidget(tips)
        right.addStretch()
        rw = QWidget()
        rw.setLayout(right)
        row.add(rw, 1)
        lay.addWidget(row)
        lay.addStretch()
        self._ov_load_fields()
        for key, w in self.ov_fields.items():
            sig = w.toggled if isinstance(w, QCheckBox) else w.valueChanged
            sig.connect(lambda _v=None, k=key: self._ov_field_changed(k))
        return page

    def _ov_load_fields(self):
        opts = omni.gen_options(self.config)
        for key, w in self.ov_fields.items():
            w.blockSignals(True)
            if isinstance(w, QCheckBox):
                w.setChecked(bool(opts[key]))
            else:
                w.setValue(opts[key])
            w.blockSignals(False)

    def _ov_field_changed(self, key: str):
        w = self.ov_fields[key]
        value = w.isChecked() if isinstance(w, QCheckBox) else w.value()
        self.config = self.config_store.save({f"ov_{key}": value})

    def _pause_card(self, fields: dict, reset, model: str) -> Card:
        """"Khoảng nghỉ giữa câu" (app side: one request per piece + silence after its mark). Its widgets go into
        `fields` under the pause_* names, so the page saves them with its own prefix (ov_ / vx_)."""
        pau = Card("⏸  Khoảng nghỉ giữa câu", "teal",
                   f"{model} có thể đọc liền các câu ngắn (“Gold. pearls. silk.”). Bật mục này để app đọc từng cụm rồi chèn "
                   "đúng chừng ấy giây lặng sau mỗi dấu câu NẰM GIỮA đoạn — cuối đoạn không thêm. Đặt 0 = không ngắt "
                   f"ở dấu đó. Đoạn có nhiều dấu câu sẽ đọc lâu hơn (mỗi cụm là một lần tạo). Chỉ áp dụng cho giọng {model}.")
        c = QCheckBox("⏸ Bật khoảng nghỉ theo dấu câu")
        if model == "OmniVoice":
            c.setToolTip("Không áp dụng khi đặt Thời lượng (s) > 0.")
        fields["pause_enabled"] = c
        pau.add(c)
        pg = QGridLayout()
        pg.setHorizontalSpacing(10)
        pg.setVerticalSpacing(8)
        marks = [("pause_comma", "Dấu phẩy  ,"), ("pause_semicolon", "Chấm phẩy, hai chấm  ; :"),
                 ("pause_period", "Dấu chấm, hỏi, than  . ? !"), ("pause_ellipsis", "Ba chấm  … ..."),
                 ("pause_paragraph", "Sang đoạn mới (cách 1 dòng trống)")]
        for i, (key, text) in enumerate(marks):
            w = QDoubleSpinBox()
            w.setRange(0.0, 5.0)
            w.setSingleStep(0.05)
            w.setDecimals(2)
            w.setSuffix(" giây")
            w.setToolTip(f"Mặc định {omni.PAUSE_DEFAULTS[key]:g} giây. 0 = không ngắt ở dấu này. Khoảng lặng tự nhiên ở hai "
                         "đầu mỗi cụm đã được tính vào, nên nghe đúng bằng số này.")
            pg.addWidget(label(text, role="field"), i, 0)
            pg.addWidget(w, i, 1)
            fields[key] = w
        pg.setColumnStretch(1, 1)
        pau.add(pg)
        pr = QHBoxLayout()
        pr.addWidget(button("↺ Về mặc định", size="small", tint="amber", slot=reset))
        pr.addStretch()
        pau.add(pr)
        return pau

    def _ov_reset(self, pause: bool = False):
        """Each card resets only its own settings."""
        self.config = self.config_store.save({f"ov_{k}": v for k, v in omni.ALL_DEFAULTS.items()
                                              if (k in omni.PAUSE_DEFAULTS) == pause})
        self._ov_load_fields()
        self.log("↺ Khoảng nghỉ giữa câu đã về mặc định." if pause else "↺ Thông số OmniVoice đã về mặc định.")

    def _omni_busy(self) -> bool:
        return bool(self.omni_worker and self.omni_worker.isRunning())

    def _refresh_omni(self):
        """Engine status on the OmniVoice page, the Settings card and the header chip."""
        reason = omni.unsupported_reason()
        installed = omni.is_installed()
        info = omni.install_info()
        if reason:
            status, detail = "❌ Máy này không chạy được OmniVoice", reason
        elif installed:
            run = (f"đang chạy trên {omni.ENGINE.device}" if omni.ENGINE.running() and omni.ENGINE.device
                   else ("đang chạy" if omni.ENGINE.running() else "đang nghỉ (tự bật khi cần)"))
            status = f"🟢 Đã cài • {run}"
            bits = [f"OmniVoice {info.get('omnivoice', '?')}", f"PyTorch {info.get('torch', '?')}",
                    info.get("gpu") or info.get("label", "")]
            detail = "  •  ".join(b for b in bits if b) + f"\n📁 {omni.ROOT}"
            if info.get("plan") == "cuda" and not info.get("cuda"):
                detail += "\n⚠ PyTorch không thấy GPU NVIDIA — cập nhật driver rồi bấm Cài lại; hiện đang chạy bằng CPU."
            if info.get("plan") == "cpu":
                detail += "\n🐢 Đang dùng CPU: đọc chậm hơn GPU nhiều lần (1 phút audio có thể mất vài phút)."
        else:
            plan = {}
            if hasattr(self, "omni_hardware"):
                if omni.nvidia_known() or sys.platform == "darwin":
                    plan = omni.torch_plan(self.config.get("ov_hardware", "auto"))
                else:                                    # asking the driver can take seconds: not on the UI thread
                    plan = {"label": "đang dò card đồ hoạ…", "gb": 14}
                    if not getattr(self, "_probing_gpu", False):
                        self._probing_gpu = True
                        self._run(lambda *_a: omni.has_nvidia(), lambda _r: self._refresh_omni(),
                                  lambda _e: None).quiet = True
            status = "⚪ Chưa cài bộ máy"
            detail = (f"Bấm Cài đặt: app tự tải Python riêng, PyTorch ({plan.get('label', '')}) và OmniVoice vào "
                      f"{omni.ROOT} — cần khoảng {plan.get('gb', 8)} GB trống và mạng ổn định; model tải thêm ở lần đọc đầu.")
        if hasattr(self, "omni_status"):
            busy = self._omni_busy()
            self.omni_status.setText(status)
            self.omni_detail.setText(detail)
            if not busy:
                self.omni_install_btn.setText("⬇   Cài lại bộ máy" if installed else "⬇   Cài đặt bộ máy")
                self.omni_install_btn.setProperty("variant", None if installed else "violet")
                self.omni_install_btn.setProperty("size", None if installed else "big")
                st = self.omni_install_btn.style()
                st.unpolish(self.omni_install_btn)
                st.polish(self.omni_install_btn)
                self.omni_install_btn.setEnabled(not reason)
            self.omni_hardware.setEnabled(not busy and not reason and sys.platform != "darwin")
            self.omni_load_btn.setEnabled(installed and not busy)
            self.omni_stop_btn.setEnabled(omni.ENGINE.running() and not busy)
            self.omni_remove_btn.setEnabled(installed and not busy and not omni.fake_mode())
            self.design_btn.setEnabled(not busy)
        if hasattr(self, "ov_settings_status"):
            self.ov_settings_status.setText(status + ("" if installed or reason else " — cài ở trang 🌍 OmniVoice."))
        self._refresh_vox()
        if hasattr(self, "chip_omni"):
            self.chip_omni.setText(("🟢" if installed else "⚪") + " OmniVoice")
            self.chip_omni.setToolTip("Bộ máy OmniVoice đã cài — bấm để mở trang" if installed
                                      else "Chưa cài bộ máy OmniVoice (miễn phí) — bấm để mở trang")

    def omni_install(self):
        if self._omni_busy():
            self.omni_worker.cancel()
            self.omni_install_btn.setEnabled(False)
            self.log("⏹ Đang dừng cài đặt…")
            return
        if self._busy():
            QMessageBox.warning(self, "Đang có tác vụ chạy", "Hãy chờ tác vụ đang chạy xong rồi cài bộ máy.")
            return
        hardware = self.omni_hardware.currentData() or "auto"
        plan = omni.torch_plan(hardware)
        if QMessageBox.question(
                self, "Cài bộ máy OmniVoice",
                f"App sẽ tải và cài vào máy:\n  • Python riêng cho OmniVoice\n  • PyTorch {omni.TORCH_VERSION} cho {plan['label']}\n"
                f"  • OmniVoice {omni.OMNIVOICE_VERSION}\n\nCần khoảng {plan['gb']} GB trống và 5–30 phút tùy mạng. "
                "Trong lúc cài vẫn dùng được giọng Inworld.\n\nBắt đầu cài?") != QMessageBox.StandardButton.Yes:
            return
        self.omni_install_btn.setText("⏹   Dừng cài đặt")
        self.omni_progress.setRange(0, 100)
        self.omni_progress.setValue(0)
        self.omni_progress.show()

        def job(log, cancelled, progress):
            return omni.install(log, cancelled, progress, hardware)

        def ok(info):
            self.log(f"✅ Đã cài OmniVoice {info.get('omnivoice')} (PyTorch {info.get('torch')}, "
                     f"{info.get('gpu') or info.get('label')}). Vào 🧬 Clone giọng hoặc thiết kế giọng để bắt đầu.")
            QMessageBox.information(self, "Đã cài OmniVoice",
                                    "✅ Bộ máy OmniVoice đã sẵn sàng.\n\nLần đọc đầu tiên sẽ tải model về máy (vài GB), "
                                    "các lần sau chạy ngay.")

        def bad(err):
            self.log("❌ Cài OmniVoice không thành công: " + err)
            if "Đã dừng" not in err:
                QMessageBox.critical(self, "Cài OmniVoice thất bại", err[:1500])

        def fin():
            self.omni_progress.hide()
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(job, ok, bad, progress=self.omni_progress.setValue, finished=fin)
        self._refresh_omni()

    def omni_load(self):
        if not self._provider_ready("OmniVoice") or self._omni_busy():
            return
        model = self._ov_model()
        self.omni_progress.setRange(0, 0)
        self.omni_progress.show()

        def job(log, cancelled, progress):
            return omni.ENGINE.request({"cmd": "load", "model": model}, log=log, cancel=cancelled)

        def fin():
            self.omni_progress.hide()
            self.omni_progress.setRange(0, 100)
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(job, lambda _r: self.log(f"✅ OmniVoice đã nạp model {model}."),
                                     lambda e: (self.log("❌ Nạp model OmniVoice lỗi: " + e),
                                                "Đã dừng" in e or QMessageBox.critical(self, "Nạp model thất bại", e[:1500])),
                                     finished=fin)
        self._refresh_omni()

    def omni_stop(self):
        omni.ENGINE.stop()
        self.log("⏹ Đã tắt bộ máy OmniVoice (tự bật lại khi cần).")
        self._refresh_omni()

    def omni_uninstall(self):
        if self._busy():
            QMessageBox.warning(self, "Đang có tác vụ chạy", "Hãy chờ tác vụ đang chạy xong rồi gỡ bộ máy.")
            return
        if QMessageBox.question(self, "Gỡ bộ máy OmniVoice",
                                "Xóa bộ máy OmniVoice (gồm cả VoxCPM2 nếu đã cài) và các model đã tải để lấy lại dung lượng?\n\n"
                                "Các giọng OmniVoice đã lưu được giữ lại và dùng tiếp được sau khi cài lại."
                                ) != QMessageBox.StandardButton.Yes:
            return

        def fin():
            self.omni_worker = None
            self._refresh_omni()

        self.omni_worker = self._run(lambda log, cancelled, progress: omni.uninstall(),
                                     lambda _r: self.log("🗑 Đã gỡ bộ máy OmniVoice."),
                                     lambda e: self.log("❌ Gỡ bộ máy lỗi: " + e), finished=fin)
        self._refresh_omni()

    # ---- voice design
    def _design_lang_changed(self):
        cur = self.design_text.toPlainText().strip()
        if cur in DESIGN_TEXT.values() or not cur:
            self.design_text.setPlainText(DESIGN_TEXT.get(self.design_lang.currentData(), DESIGN_TEXT["vi"]))

    def _design_instruct(self) -> str:
        return omni.build_instruct(c.currentData() for c in self.design_combos)

    def design_preview(self):
        if not self._provider_ready("OmniVoice"):
            return
        text = self.design_text.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "Thiếu câu đọc thử", "Hãy nhập câu đọc thử.")
            return
        instruct, lang, model = self._design_instruct(), self.design_lang.currentData() or "", self._ov_model()
        problem = omni.check_instruct(instruct)
        if problem:
            QMessageBox.warning(self, "Thuộc tính giọng chưa hợp lệ", problem)
            return
        options = {**omni.gen_options(self.config), "duration": 0.0, "seed": 0}
        out = APP_DIR / "preview" / f"design_{datetime.now():%H%M%S}.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        cfg = dict(self.config)
        self.design_btn.setEnabled(False)
        self.design_btn.setText("⏳   Đang tạo…")
        self.design_status.setText("")
        self.log(f"🎨 Thiết kế giọng OmniVoice: {instruct or 'tự động (Auto Voice)'}…")

        def job(log, cancelled, progress):
            p = build_provider("OmniVoice", {}, cfg, log=log, cancel=cancelled)
            return p.design(text, instruct, str(out), language=lang, model=model, options=options)

        def ok(path):
            self.design_last = {"wav": path, "text": text, "instruct": instruct, "language": lang}
            self.design_save_btn.setEnabled(True)
            self.design_play_btn.setEnabled(True)
            self.design_status.setText(f"✅ Đã tạo giọng thử ({instruct or 'tự động'}). Ưng thì đặt tên và bấm 💾 Lưu; "
                                       "chưa ưng thì bấm Tạo thử lần nữa.")
            self.design_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['ok']}")
            self.log(f"✅ Giọng thử: {path}")
            self.open_path(path)

        def bad(err):
            self.design_status.setText("❌ " + err)
            self.design_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']}")
            self.log("❌ Thiết kế giọng lỗi: " + err)

        def fin():
            self.design_btn.setText("▶   Tạo thử giọng")
            self.design_btn.setEnabled(True)
            self._refresh_omni()

        self._run(job, ok, bad, finished=fin)

    def design_save(self):
        d = self.design_last
        if not d or not Path(d["wav"]).is_file():
            return
        name = self.design_name.text().strip() or ("Giọng thiết kế " + (d["instruct"] or "tự động"))[:60]
        cfg, model = dict(self.config), self._ov_model()
        self.design_save_btn.setEnabled(False)
        self.log(f"💾 Đang lưu giọng thiết kế “{name}”…")

        def job(log, cancelled, progress):
            p = build_provider("OmniVoice", {}, cfg, log=log, cancel=cancelled)
            return p.clone_voice(d["wav"], name, d["language"], ref_text=d["text"], model=model)

        def ok(voice_id):
            self._add_voice("OmniVoice", voice_id, name, d["language"],
                            {"ov_kind": "design", "instruct": d["instruct"], "ref_text": d["text"]})
            self.refresh_voices()
            self.design_last = None
            self.design_play_btn.setEnabled(False)
            self.design_name.clear()
            self.design_status.setText(f"✅ Đã lưu “{name}” vào thư viện — chọn nó ở trang Đọc văn bản / Hàng loạt.")
            self.log(f"✅ Đã lưu giọng thiết kế: {name} → {voice_id}")
            self.use_voice_id("OmniVoice", voice_id, switch=False)

        def bad(err):
            self.design_save_btn.setEnabled(True)
            self.log("❌ Lưu giọng thiết kế lỗi: " + err)
            QMessageBox.critical(self, "Lưu giọng thất bại", err[:1500])

        self._run(job, ok, bad)

    # ================================================================ usage page
    def _page_usage(self):
        page, lay, head = self._page(
            "📈", "Mức dùng Inworld",
            "Inworld không có API đọc số dư/usage, nên bấm 🔄 Đồng bộ và chép số ở trang Billing/Usage vào — "
            "app lấy đúng số đó làm mốc rồi tự cộng mỗi lần đọc sau đó.", "violet")
        head.addWidget(button("🔄  Đồng bộ với Inworld", variant="violet", slot=self.sync_usage,
                              tip="Chép số dư ở Billing và số ký tự ở Usage của Inworld vào app"))

        bal = Card("💳  Số dư & gói", "violet")
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.usage_plan = QComboBox()
        for code, lbl, _fee, _cr in usage.PLANS:
            self.usage_plan.addItem(lbl, code)
        self.usage_plan.setToolTip("Gói đang dùng trên Inworld (xem ở Billing › Plan). Quyết định giá mỗi ký tự.")
        self.usage_budget = QDoubleSpinBox()
        self.usage_budget.setRange(0, 1_000_000)
        self.usage_budget.setDecimals(2)
        self.usage_budget.setPrefix("$ ")
        self.usage_budget.setToolTip("Credit tính là 100 % (mặc định = credit hằng tháng của gói). "
                                     "Chưa đồng bộ số dư thì app lấy số này trừ dần.")
        self.usage_plan.currentIndexChanged.connect(lambda _: self._usage_settings_changed(plan_changed=True))
        self.usage_budget.editingFinished.connect(self._usage_settings_changed)
        g.addWidget(label("📦 Gói", role="field"), 0, 0)
        g.addWidget(self.usage_plan, 0, 1)
        g.addWidget(label("🎯 Credit 100%", role="field"), 0, 2)
        g.addWidget(self.usage_budget, 0, 3)
        g.setColumnStretch(1, 2)
        g.setColumnStretch(3, 1)
        bal.add(g)
        self.u_tile_left = StatTile("Số dư còn lại", "green", "💰")
        self.u_tile_chars_left = StatTile("Ký tự còn đọc được", "violet", "🧮")
        self.u_tile_spent = StatTile("Đã dùng trong kỳ", "orange", "💸")
        self.u_tile_sync = StatTile("Đồng bộ lần cuối", "blue", "🔄")
        bal.add(self._tile_grid((self.u_tile_left, self.u_tile_chars_left), (self.u_tile_spent, self.u_tile_sync)))
        self.usage_bar = QProgressBar()
        self.usage_bar.setRange(0, 1000)
        bal.add(self.usage_bar)
        self.usage_detail = label("", role="hint", wrap=True)
        self.usage_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bal.add(self.usage_detail)
        r = QHBoxLayout()
        r.addWidget(button("🔗 Mở Billing", tint="violet", tip="Xem gói và số dư thật trên Inworld",
                           slot=lambda: QDesktopServices.openUrl(QUrl(usage.BILLING_URL))))
        r.addWidget(button("📈 Mở Usage", tint="blue", tip="Xem biểu đồ sử dụng thật trên Inworld",
                           slot=lambda: QDesktopServices.openUrl(QUrl(usage.USAGE_URL))))
        r.addStretch()
        bal.add(r)
        lay.addWidget(bal)

        hist = Card("📊  Lịch sử sử dụng — Text-to-Speech", "blue",
                    "Giống trang Usage của Inworld: ngày theo giờ UTC, tiền là ước tính theo bảng giá của gói.")
        top = QHBoxLayout()
        top.setSpacing(10)
        self.usage_view = ChoiceRow([(k, lb, "blue") for k, lb, _d in usage.VIEWS])
        self.usage_view.set_value(self.config.get("usage_view") or "30d")
        self.usage_view.changed.connect(self._usage_view_changed)
        self.usage_group = ChoiceRow([("model", "🧠 Theo model", "violet"), ("total", "Σ Tổng", "teal")])
        self.usage_group.set_value(self.config.get("usage_group") or "model")
        self.usage_group.changed.connect(self._usage_view_changed)
        top.addWidget(self.usage_view)
        top.addStretch()
        top.addWidget(self.usage_group)
        hist.add(top)
        self.u_tile_range_chars = StatTile("Ký tự", "blue", "🔤")
        self.u_tile_range_cost = StatTile("Chi phí ước tính", "orange", "💵")
        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        tiles.addWidget(self.u_tile_range_chars, 1)
        tiles.addWidget(self.u_tile_range_cost, 1)
        hist.add(tiles)
        charts = ResponsiveRow(820, spacing=12)
        self.responsive.append(charts)
        self.usage_chart = UsageBarChart()
        self.usage_donut = UsageDonut()
        charts.add(self.usage_chart, 3)
        charts.add(self.usage_donut, 1, fixed_width=230)
        hist.add(charts)
        self.usage_legend = label("", role="hint", wrap=True)
        self.usage_legend.setTextFormat(Qt.TextFormat.RichText)
        hist.add(self.usage_legend)
        self.usage_table = QTableWidget(0, 4)
        self.usage_table.setHorizontalHeaderLabels(["Model", "Ký tự", "Tiền ước tính", "Tỷ lệ"])
        self.usage_table.verticalHeader().setVisible(False)
        self.usage_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.usage_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.usage_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hh = self.usage_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hist.add(self.usage_table)
        self.usage_note = label("", role="hint", wrap=True)
        hist.add(self.usage_note)
        lay.addWidget(hist)
        lay.addStretch()
        return page

    def _tile_grid(self, *pairs):
        tiles = ResponsiveRow(1060, spacing=10)      # 4 in a row when wide, 2 × 2 when narrow
        self.responsive.append(tiles)
        for pair in pairs:
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(10)
            for t in pair:
                t.setMinimumWidth(0)
                hl.addWidget(t, 1)
            tiles.add(holder, 1)
        return tiles

    def _usage_data(self) -> dict:
        raw = self.config.get("inworld_usage")
        if raw is None or raw is not self._usage_memo[0]:
            self._usage_memo = (raw, usage.normalize(raw))
        return self._usage_memo[1]

    def _usage_settings_changed(self, plan_changed: bool = False):
        plan = self.usage_plan.currentData() or "on_demand"
        budget = None if plan_changed else float(self.usage_budget.value())
        d = usage.set_plan(self._usage_data(), plan, budget)
        self.config = self.config_store.save({"inworld_usage": d})
        self._refresh_usage()

    def _usage_view_changed(self, _v=None):
        self.config = self.config_store.save({"usage_view": self.usage_view.value(),
                                              "usage_group": self.usage_group.value()})
        self._refresh_usage()

    def sync_usage(self):
        from dialogs import SyncUsageDialog
        dlg = SyncUsageDialog(self._usage_data(), self)
        if not dlg.exec() or not dlg.values:
            return
        balance, chars, days = dlg.values
        self.apply_usage_sync(balance, chars, days)

    def apply_usage_sync(self, balance, chars: dict, days: int):
        d = usage.sync(self._usage_data(), balance, chars, days)
        self.config = self.config_store.save({"inworld_usage": d})
        s = d["sync"]
        bits = []
        if balance is not None:
            bits.append(f"số dư {usage.fmt_usd(balance)}")
        if chars:
            bits.append(f"{usage.fmt_int(sum(chars.values()))} ký tự/{days} ngày "
                        f"(thêm {usage.fmt_int(sum(s['adj'].values()))} ký tự đọc ngoài app hoặc trước khi app ghi)")
        self.log("🔄 Đã đồng bộ với Inworld: " + ", ".join(bits) + ".")
        if chars and VIEW_FOR_DAYS.get(days) and usage.VIEW_DAYS.get(self.usage_view.value(), 30) < days:
            self.usage_view.set_value(VIEW_FOR_DAYS[days])
            self.config = self.config_store.save({"usage_view": VIEW_FOR_DAYS[days]})
        self._refresh_usage()

    def _record_usage(self, provider: str, model: str, chars: int):
        """Main thread only: add billed characters to the Inworld history."""
        if provider != "Inworld" or not chars:
            return
        self.config = self.config_store.save({"inworld_usage": usage.record(self._usage_data(), model, chars)})
        self._refresh_usage()

    def _usage_model(self) -> str:
        t = self.tts_model.currentText() if hasattr(self, "tts_model") else ""
        return t if t.startswith("inworld") else usage.DEFAULT_MODEL

    def _refresh_usage(self):
        if not hasattr(self, "usage_plan"):
            return
        d = self._usage_data()
        model = self._usage_model()
        su = usage.summary(d, model)
        for w in (self.usage_plan, self.usage_budget):
            w.blockSignals(True)
        self.usage_plan.setCurrentIndex(max(0, self.usage_plan.findData(su["plan"])))
        self.usage_budget.setValue(d["budget"])
        for w in (self.usage_plan, self.usage_budget):
            w.blockSignals(False)
        s = su["sync"]
        self.u_tile_sync.set(usage.fmt_ago(s["at"]) if s else "Chưa")
        self.u_tile_spent.set(usage.fmt_usd(su["spent"]))
        if su["budget"] > 0:
            self.u_tile_left.set(f"{usage.fmt_usd(su['remaining'])}  ({su['left_pct']:.0f}%)")
            self.u_tile_chars_left.set("~" + usage.fmt_int(su["chars_left"]))
            self.usage_bar.setValue(int(round(su["left_pct"] * 10)))
            self.usage_bar.setFormat(f"Còn {su['left_pct']:.1f}%  •  đã dùng {su['used_pct']:.1f}%")
            accent = "green" if su["left_pct"] > 30 else ("amber" if su["left_pct"] > 10 else "red")
        else:
            self.u_tile_left.set("—")
            self.u_tile_chars_left.set("—")
            self.usage_bar.setValue(0)
            self.usage_bar.setFormat("Bấm 🔄 Đồng bộ và nhập số dư ở Billing để xem % còn lại")
            accent = "amber"
        if self.usage_bar.property("accent") != accent:
            self.usage_bar.setProperty("accent", accent)
            st = self.usage_bar.style()
            st.unpolish(self.usage_bar)
            st.polish(self.usage_bar)
        anchor = datetime.fromtimestamp(su["anchor"]).strftime("%d/%m %H:%M")
        if su["source"] == "sync":
            first = (f"💰 Số dư Billing {usage.fmt_usd(su['base'])} (đồng bộ {usage.fmt_ago(s['bal_at'])}) "
                     f"− {usage.fmt_int(su['chars_after'])} ký tự đọc trong app từ {anchor} "
                     f"({usage.fmt_usd(su['spent_after'])})")
        else:
            first = (f"🎯 Chưa đồng bộ số dư: lấy credit {usage.fmt_usd(su['base'])} − {usage.fmt_int(su['chars_after'])} "
                     f"ký tự đọc trong app từ {anchor} ({usage.fmt_usd(su['spent_after'])})")
        self.usage_detail.setText("\n".join([
            first,
            f"📦 {su['plan_label']}  •  💵 Giá {model}: {usage.fmt_usd(su['rate'])} / 1 triệu ký tự  •  "
            f"{su['requests']} lần đọc đã ghi",
            "ℹ Inworld cập nhật trang Usage khoảng mỗi giờ, nên các lần đọc trong 1–2 giờ gần nhất được app tự cộng "
            "thêm. Nếu lệch, bấm 🔄 Đồng bộ lại.",
        ]))
        self._usage_dirty = self.stack.currentIndex() != PAGE_USAGE      # charts and table: only when looked at
        if not self._usage_dirty:
            self._refresh_usage_history(d)
        # header chip + TTS page line
        if su["budget"] > 0:
            self.chip_usage.setText(f"💳 Inworld còn {su['left_pct']:.0f}%")
            self.chip_usage.setToolTip(f"Còn {usage.fmt_usd(su['remaining'])} / {usage.fmt_usd(su['budget'])} "
                                       f"• ~{usage.fmt_int(su['chars_left'])} ký tự ({model}) • bấm để xem chi tiết")
        else:
            self.chip_usage.setText(f"💳 {usage.fmt_usd(su['spent_after'])}")
            self.chip_usage.setToolTip("Đã dùng trên Inworld (app tự tính). Bấm để mở 📈 Mức dùng và đồng bộ số dư.")
        self._usage_chip_on = bool(su["chars"] or su["budget"])
        self._apply_responsive()
        self._update_counter()

    def _refresh_usage_history(self, d: dict):
        se = usage.series(d, self.usage_view.value())
        by_model = self.usage_group.value() == "model"
        colors = {m: usage.model_color(m, se["models"]) for m in se["models"]}
        view_label = dict((k, lb) for k, lb, _d in usage.VIEWS)[se["view"]]
        self.u_tile_range_chars.caption.setText(f"🔤  Ký tự — {view_label} qua")
        self.u_tile_range_chars.set(usage.fmt_int(se["chars"]))
        self.u_tile_range_cost.set(usage.fmt_usd(se["cost"]))
        self.usage_chart.set_data(se, colors, by_model)
        if by_model:
            self.usage_donut.set_parts([(m, se["totals"][m]["chars"], colors[m]) for m in se["models"]])
            legend = "   ".join(f"<span style='color:{colors[m]}'>●</span> {m}" for m in se["models"])
        else:
            self.usage_donut.set_parts([("Tổng", se["chars"], TOTAL_COLOR)])
            legend = f"<span style='color:{TOTAL_COLOR}'>●</span> Tổng"
        if se["sync_included"]:
            legend += "   ▨ = số đồng bộ từ Inworld (đọc ngoài app / trước khi app ghi)"
        self.usage_legend.setText(legend or "Chưa có lần đọc nào trong khung này.")
        rows = se["models"] if by_model else []
        t = self.usage_table
        t.setRowCount(len(rows) + 1)
        total = se["chars"] or 1

        def put(r, c, text, bold=False, align_right=True, color=None, tip=""):
            it = QTableWidgetItem(text)
            if align_right:
                it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            if bold:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            if color:
                it.setForeground(QColor(color))
            if tip:
                it.setToolTip(tip)
            t.setItem(r, c, it)

        for r, m in enumerate(rows):
            x = se["totals"][m]
            tip = (f"Đọc trong app: {usage.fmt_int(x['app'])} • đồng bộ từ Inworld: {usage.fmt_int(x['sync'])}"
                   if x["sync"] else "")
            put(r, 0, f"●  {m}", align_right=False, color=colors[m], tip=tip)
            put(r, 1, usage.fmt_int(x["chars"]), tip=tip)
            put(r, 2, usage.fmt_usd(x["cost"]))
            put(r, 3, f"{x['chars'] / total * 100:.0f}%")
        last = len(rows)
        put(last, 0, "Tổng", bold=True, align_right=False)
        put(last, 1, usage.fmt_int(se["chars"]), bold=True)
        put(last, 2, usage.fmt_usd(se["cost"]), bold=True)
        put(last, 3, "100%" if se["chars"] else "—", bold=True)
        t.resizeRowsToContents()
        h = t.horizontalHeader().height() + sum(t.rowHeight(i) for i in range(t.rowCount())) + 4
        t.setFixedHeight(h)
        s = d.get("sync")
        if se["note"]:
            self.usage_note.setText("ℹ " + se["note"])
        elif s and s.get("chars"):
            self.usage_note.setText(
                f"ℹ Lần đồng bộ {usage.fmt_ago(s['at'])}: Inworld báo {usage.fmt_int(sum(s['chars'].values()))} ký tự "
                f"trong {s['days']} ngày; app cộng thêm các lần đọc sau đó.")
        else:
            self.usage_note.setText("ℹ Chỉ gồm các lần đọc trong app này. Bấm 🔄 Đồng bộ với Inworld để thêm phần "
                                    "đọc ở nơi khác (Playground, API key khác, bản app cũ) cho khớp trang Usage.")

    # ---------------------------------------------------------------- guide
    def _page_update(self):
        page, lay, _ = self._page("🔄", "Cập nhật phần mềm",
                                  "Tự kiểm tra, tải và cài bản mới từ GitHub — không cần tải lại bằng tay.", "teal")
        row = ResponsiveRow(900)
        self.responsive.append(row)
        info = Card("Phiên bản", "teal")
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        cur = label(APP_VERSION, role="cardTitle", accent="teal")
        cur.setStyleSheet("font-size: 22pt; font-weight: 800;")
        self.upd_kind = label(updater.KIND_TEXT.get(updater.install_kind(), ""), role="muted", wrap=True)
        repo_txt = (f"<a href='https://github.com/{GITHUB_REPO}/releases'>github.com/{GITHUB_REPO}</a>"
                    if updater.repo_configured() else "(chưa cấu hình)")
        repo = QLabel(repo_txt)
        repo.setOpenExternalLinks(True)
        repo.setWordWrap(True)
        self.upd_last = label(self.config.get("last_update_check") or "Chưa kiểm tra", role="muted")
        for r, (t, w) in enumerate([("📦 Đang dùng", cur), ("💻 Kiểu cài đặt", self.upd_kind),
                                    ("☁ Nguồn cập nhật", repo), ("🕒 Kiểm tra lần cuối", self.upd_last)]):
            g.addWidget(label(t, role="field"), r, 0, Qt.AlignmentFlag.AlignTop)
            g.addWidget(w, r, 1)
        g.setColumnStretch(1, 1)
        info.add(g)
        self.upd_auto = QCheckBox("Tự kiểm tra bản mới khi mở ứng dụng (và 6 giờ/lần)")
        self.upd_auto.setChecked(bool(self.config.get("auto_update", True)))
        self.upd_auto.toggled.connect(lambda on: setattr(self, "config", self.config_store.save({"auto_update": on})))
        info.add(self.upd_auto)
        self.upd_check_btn = button("🔍   Kiểm tra cập nhật", variant="teal", size="big",
                                    slot=lambda: self.check_updates(silent=False))
        info.add(self.upd_check_btn)
        self.upd_install_btn = button("⬇   Tải && cài bản mới", variant="green", size="big", slot=self.install_update)
        self.upd_install_btn.setEnabled(False)
        info.add(self.upd_install_btn)
        self.upd_progress = QProgressBar()
        self.upd_progress.setProperty("accent", "green")
        self.upd_progress.hide()
        info.add(self.upd_progress)
        self.upd_status = label("", role="hint", wrap=True)
        info.add(self.upd_status)
        br = QHBoxLayout()
        br.addWidget(button("🌐 Trang phát hành", tint="blue", slot=self._open_release_page))
        br.addWidget(button("📝 Nhật ký cập nhật", tint="violet",
                            slot=lambda: self.open_path(str(APP_DIR / "updates" / "update_log.txt"))))
        br.addStretch()
        info.add(br)
        info.body.addStretch()
        row.add(info, 0, 430)

        notes = Card("Có gì mới", "violet")
        self.upd_notes = QTextBrowser()
        self.upd_notes.setOpenExternalLinks(True)
        self.upd_notes.setMinimumHeight(260)
        self.upd_notes.setMarkdown("Bấm **🔍 Kiểm tra cập nhật** để xem ghi chú của bản mới nhất.")
        notes.add(self.upd_notes)
        row.add(notes, 1)
        lay.addWidget(row, 1)
        return page

    # ================================================================ updates
    def _open_release_page(self):
        url = (self.latest_release.html_url if self.latest_release
               else f"https://github.com/{GITHUB_REPO}/releases")
        QDesktopServices.openUrl(QUrl(url))

    def _busy(self) -> bool:
        return any(w.isRunning() for w in list(self.workers) if w is not self.update_worker)

    def check_updates(self, silent: bool = False):
        if self.update_worker and self.update_worker.isRunning():
            return
        if not updater.repo_configured():
            self.upd_status.setText("⚠ Bản này chưa được cấu hình kho GitHub để cập nhật.")
            return
        self.upd_check_btn.setEnabled(False)
        self.upd_status.setText("⏳ Đang kiểm tra bản mới trên GitHub…")
        self.upd_status.setStyleSheet("")

        def job(log, cancelled, progress):
            return updater.fetch_latest()

        def ok(rel):
            self.latest_release = rel
            now = datetime.now().strftime("%d/%m/%Y %H:%M")
            self.config = self.config_store.save({"last_update_check": now})
            self.upd_last.setText(now)
            notes = rel.notes.strip() or "_(Bản này không có ghi chú)_"
            self.upd_notes.setMarkdown(f"## Phiên bản {rel.version}\n\n{notes}")
            sc = STATUS_COLORS[self.mode]
            if updater.is_newer(rel.version):
                kind = updater.install_kind()
                self.upd_status.setText(f"🎉 Có bản mới {rel.version} (bạn đang dùng {APP_VERSION}).")
                self.upd_status.setStyleSheet(f"color:{sc['ok']}; font-weight:700;")
                self.upd_install_btn.setEnabled(True)
                self.upd_install_btn.setText("🌐   Tải bản mới trên GitHub" if kind == "source"
                                             else f"⬇   Tải && cài bản {rel.version}")
                self.update_chip.setText(f"⬆  Có bản mới {rel.version}")
                self.update_chip.show()
                self.log(f"🎉 Có bản mới {rel.version} — xem trang 🔄 Cập nhật.")
                if silent and rel.version != self.config.get("skip_version") and not self._busy():
                    self._ask_update(rel)
            else:
                self.upd_status.setText(f"✅ Bạn đang dùng bản mới nhất ({APP_VERSION}).")
                self.upd_status.setStyleSheet(f"color:{sc['ok']}; font-weight:600;")
                self.upd_install_btn.setEnabled(False)
                self.update_chip.hide()
                if not silent:
                    self.log(f"✅ Đang dùng bản mới nhất ({APP_VERSION}).")

        def bad(err):
            self.upd_status.setText("❌ " + err)
            self.upd_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']};")
            if not silent:
                self.log("❌ Kiểm tra cập nhật: " + err)

        def fin():
            self.upd_check_btn.setEnabled(True)

        self.update_worker = self._run(job, ok, bad, finished=fin)

    def _ask_update(self, rel):
        box = QMessageBox(QMessageBox.Icon.Information, "Có bản cập nhật mới",
                          f"🎉 Đã có TTS Clone Studio {rel.version} (bạn đang dùng {APP_VERSION}).\n\n"
                          "Cập nhật ngay? Ứng dụng sẽ tự tải, cài và mở lại.", parent=self)
        now_btn = box.addButton("⬇ Cập nhật ngay", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Để sau", QMessageBox.ButtonRole.RejectRole)
        skip_btn = box.addButton("Bỏ qua bản này", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is now_btn:
            self.go(PAGE_UPDATE)
            self.install_update(confirm=False)
        elif box.clickedButton() is skip_btn:
            self.config = self.config_store.save({"skip_version": rel.version})

    def install_update(self, confirm: bool = True):
        rel = self.latest_release
        if not rel or not updater.is_newer(rel.version):
            return
        kind = updater.install_kind()
        if kind == "source":
            QMessageBox.information(self, "Chạy từ mã nguồn",
                                    "Bạn đang chạy từ mã nguồn Python nên không tự cài được.\n"
                                    "Trang GitHub sẽ mở ra: tải bản mới (Source code zip) và giải nén đè lên thư mục cũ.")
            self._open_release_page()
            return
        if self._busy():
            QMessageBox.warning(self, "Đang có tác vụ chạy",
                                "Hãy chờ tác vụ đang chạy (đọc văn bản / hàng loạt / clone) xong rồi cập nhật.")
            return
        asset = updater.pick_asset(rel, kind)
        if not asset:
            want = updater.asset_name(rel.version, kind)
            QMessageBox.warning(self, "Thiếu file cập nhật",
                                f"Bản {rel.version} chưa có file cho máy này ({want}).\nTrang GitHub sẽ mở ra để tải tay.")
            self._open_release_page()
            return
        size_mb = (asset.get("size") or 0) / 1024 / 1024
        if confirm and QMessageBox.question(
                self, "Cập nhật",
                f"Tải bản {rel.version} ({size_mb:.0f} MB)?\n\nTải xong, ứng dụng sẽ tự đóng, cài bản mới và mở lại "
                "(khoảng 10–30 giây).") != QMessageBox.StandardButton.Yes:
            return
        dest = APP_DIR / "updates"
        self.upd_install_btn.setEnabled(False)
        self.upd_check_btn.setEnabled(False)
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setValue(0)
        self.upd_progress.show()
        self.upd_status.setText(f"⬇ Đang tải {asset['name']}…")
        self.log(f"⬇ Đang tải bản cập nhật {rel.version}…")

        def job(log, cancelled, progress):
            path = updater.download_asset(rel, asset, dest,
                                          progress=lambda g, t: progress(int(g * 100 / t)) if t else None,
                                          cancelled=cancelled)
            if kind in ("mac-app", "mac-manual"):
                staging = dest / f"mac_{rel.version}"
                app_path = updater.extract_mac_zip(path, str(staging))
                return {"new": str(app_path), "staging": str(staging), "file": path}
            return {"new": path, "staging": "", "file": path}

        def ok(res):
            self.upd_progress.setValue(100)
            if kind == "mac-manual":
                subprocess.Popen(["open", "-R", res["new"]])
                QMessageBox.information(self, "Đã tải bản mới",
                                        "Ứng dụng đang chạy từ ngoài thư mục Applications nên không tự thay được.\n"
                                        "Finder đã mở bản mới — hãy kéo TTSCloneStudio vào Applications (chọn Thay thế).")
                return
            try:
                target = updater.current_target(kind)
                updater.launch_helper(kind, new_path=res["new"], target=target,
                                      log=str(dest / "update_log.txt"), staging=res["staging"])
            except Exception as exc:  # noqa: BLE001
                self.upd_status.setText(f"❌ Không khởi chạy được trình cài: {exc}")
                self.log(f"❌ Không khởi chạy được trình cài: {exc}")
                return
            self.upd_status.setText("✅ Đã tải xong — đang đóng ứng dụng để cài bản mới…")
            self.log("🔄 Đang cài bản mới, ứng dụng sẽ tự mở lại sau ít giây…")
            self._quitting_for_update = True
            QTimer.singleShot(400, QApplication.instance().quit)

        def bad(err):
            self.upd_progress.hide()
            self.upd_status.setText("❌ " + err)
            self.upd_status.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']};")
            self.log("❌ Cập nhật lỗi: " + err)

        def fin():
            self.upd_check_btn.setEnabled(True)
            if not self._quitting_for_update and self.latest_release and updater.is_newer(self.latest_release.version):
                self.upd_install_btn.setEnabled(True)

        self.update_worker = self._run(job, ok, bad, progress=self.upd_progress.setValue, finished=fin)

    def _page_guide(self):
        page, lay, _ = self._page("📖", "Hướng dẫn nhanh", "4 bước để có file giọng đọc đầu tiên.", "cyan")
        self.guide = QTextBrowser()
        self.guide.setObjectName("Guide")
        self.guide.setOpenExternalLinks(True)
        self.guide.setMinimumHeight(430)
        lay.addWidget(self.guide, 1)
        return page

    def _guide_html(self):
        c = {k: (v[0] if self.mode == "dark" else v[2]) for k, v in ACCENTS.items()}

        def step(n, color, title, body):
            return (f"<table width='100%' cellspacing='0' cellpadding='6'><tr>"
                    f"<td width='42' valign='top'><div style='background:{color};color:white;font-weight:800;"
                    f"font-size:15pt;padding:4px 0;text-align:center'>&nbsp;{n}&nbsp;</div></td>"
                    f"<td><b style='font-size:12pt;color:{color}'>{title}</b><br>{body}</td></tr></table>")

        return (
            "<div style='font-size:10.5pt;line-height:150%'>"
            + step(1, c["amber"], "⚙ Chọn cách tạo giọng",
                   "<b>🌍 OmniVoice (miễn phí):</b> mở trang <b>OmniVoice</b>, bấm <b>⬇ Cài đặt bộ máy</b> một lần "
                   "(app tự tải Python, PyTorch và OmniVoice — vài GB; có card NVIDIA thì nhanh hơn nhiều). "
                   "<b>🌊 Inworld (trả phí theo ký tự):</b> vào <b>Cài đặt API</b>, dán key, bấm "
                   "<b>🔌 Kiểm tra kết nối</b> rồi <b>💾 Lưu</b>. Dùng cả hai cùng lúc cũng được.")
            + step(2, c["violet"], "🧬 Tạo giọng",
                   "Trang <b>Clone giọng</b>: chọn nhà cung cấp, chọn file mẫu (1 người nói, rõ, không nhạc), đặt tên, "
                   "tích xác nhận quyền rồi bấm <b>Bắt đầu Clone</b>. Với OmniVoice: mẫu 3–10 giây là đẹp nhất, kết thúc ở chỗ nghỉ (không cắt giữa từ), nên chép "
                   "đúng <b>lời thoại trong file mẫu</b> (hoặc bấm <b>📝 Tự chép lời</b>). Không có file mẫu? Trang "
                   "<b>OmniVoice › 🎨 Thiết kế giọng</b>: chọn giới tính, độ tuổi, cao độ… bấm <b>Tạo thử</b>, ưng thì "
                   "<b>💾 Lưu</b>. Giọng Inworld có sẵn: <b>☁ Duyệt giọng Inworld</b> hoặc <b>🔄 Đồng bộ Inworld</b>.")
            + step(3, c["blue"], "🗣 Đọc văn bản",
                   "Chọn giọng, dán nội dung, chọn <b>MP3</b>, <b>MP4</b> hoặc <b>Cả hai</b> rồi bấm <b>🔊 Tạo giọng đọc</b>. "
                   "Văn bản dài được tự chia đoạn và ghép liền mạch. Với Inworld có thêm <b>🎭 Delivery</b> (Ổn định / Cân bằng / "
                   "Sáng tạo), <b>✨ khử nhiễu</b> và <b>💬 chỉ dẫn</b> phong cách đọc (model inworld-tts-2). "
                   "Với OmniVoice có <b>➕ Chèn tiếng động</b> (cười, thở dài…) và <b>🎛 Thông số</b> (số bước, khử nhiễu, "
                   "ép thời lượng, đọc số thành chữ…) ở trang OmniVoice. Câu ngắn bị đọc liền (“Gold. pearls. silk.”)? Bật <b>⏸ Khoảng nghỉ giữa câu</b> ở trang OmniVoice và đặt số giây nghỉ cho dấu phẩy, dấu chấm….")
            + step(4, c["green"], "📊 Hàng loạt từ Excel",
                   "Dòng đầu là tiêu đề, ví dụ cột <b>filename</b> và <b>text</b> (bấm <b>📥 Tạo file Excel mẫu</b>). "
                   "Chọn cột, bấm <b>🚀 Chạy hàng loạt</b>. Bật <b>⏭ Bỏ qua dòng đã có file</b> để chạy tiếp khi bị ngắt; "
                   "bật <b>🔗 Gộp</b> để có thêm 1 file tổng. Chỉ muốn chạy vài dòng? Gõ vào <b>🔢 Chỉ chạy STT</b>, "
                   "ví dụ <code>1-10, 15, 20-</code> (số STT ở cột đầu bảng). Nhiều file Excel một lần: chọn file + giọng + "
                   "thư mục rồi bấm <b>➕ Thêm vào hàng chờ</b>, lặp lại cho từng file (mỗi file giữ cài đặt riêng), "
                   "rồi bấm <b>▶ Chạy hàng chờ</b>. Làm video bằng CapCut Draft Studio? Để bật "
                   "<b>⏱ Ghi mốc thời gian từng từ</b>: MP3 mang theo lúc từng từ được đọc nên đồ họa chữ hiện "
                   "đúng lúc giọng nói tới. Mỗi dòng một giọng: thêm cột <b>voice</b> ghi tên giọng trong Thư viện (và cột "
                   "<b>speed</b> nếu muốn). Sửa vài dòng trong Excel rồi chạy lại: app chỉ đọc lại <b>dòng đã sửa</b>. "
                   "Dòng có dấu <b>⚠ Nghe lại</b> là dòng nên nghe thử; bấm <b>🎲 Đọc lại dòng chọn</b> để lấy bản khác.")
            + f"<p style='color:{c['blue']}'><b>📖 Đọc sai tên riêng?</b> Mở <b>Từ điển phát âm</b> (trang Đọc văn bản hoặc Hàng "
              "loạt), ghi từ gốc và cách đọc — dùng cho mọi giọng. Chèn khoảng nghỉ: viết <code>[pause 1s]</code> vào văn bản "
              "hoặc ô Excel; đọc chậm/nhanh một đoạn: <code>[slow]…[/slow]</code>, <code>[fast]…[/fast]</code>. "
              "<b>🎚 Cân âm lượng</b> đưa mọi file về cùng độ to.</p>"
            + f"<p style='color:{c['cyan']}'><b>💎 VoxCPM2 hay 🌍 OmniVoice?</b> Cả hai miễn phí và chạy trên máy. VoxCPM2 được dùng "
              "cho mục đích thương mại, âm thanh 48 kHz, 30 ngôn ngữ, cần khoảng 8 GB VRAM. OmniVoice có 600+ ngôn ngữ, nhẹ hơn, "
              "nhưng model của nó chỉ cho dùng <b>phi thương mại</b>.</p>"
            + f"<p style='color:{c['violet']}'><b>📈 Mức dùng Inworld:</b> Inworld không cho app đọc số dư, nên ở trang "
              "<b>Mức dùng</b> bấm <b>🔄 Đồng bộ với Inworld</b> và chép vào: số dư ở trang <b>Billing</b>, số ký tự "
              "(tổng và từng model) ở trang <b>Usage</b>. App lấy đúng số đó làm mốc, tự cộng mỗi lần đọc sau đó, vẽ "
              "biểu đồ 24 giờ / 7 / 30 / 90 ngày theo model và hiện % còn lại (nút <b>💳</b> trên thanh tiêu đề). "
              "Thỉnh thoảng đồng bộ lại (ví dụ đầu tháng, sau khi nạp tiền) để luôn khớp.</p>"
            + f"<p style='color:{c['pink']}'><b>🎬 Video MP4:</b> chọn ảnh nền và khung hình ở trang <b>Video MP4</b>. "
              "Video = ảnh tĩnh + giọng đọc, chuẩn H.264/AAC phát được trên YouTube, Facebook, TikTok.</p>"
            + f"<p style='color:{c['teal']}'><b>🔄 Cập nhật:</b> ứng dụng tự kiểm tra bản mới khi mở. Có bản mới sẽ hiện nút "
              "<b>⬆ Có bản mới</b> trên thanh tiêu đề — bấm là tự tải, cài và mở lại. Dữ liệu, giọng và API key được giữ nguyên.</p>"
            + f"<p style='color:{c['violet']}'><b>🌍 OmniVoice:</b> chạy hoàn toàn trên máy bạn nên không tốn phí và không "
              "giới hạn ký tự; đổi lại cần ổ đĩa trống (khoảng 8–14 GB) và máy càng mạnh đọc càng nhanh. Lần đọc đầu tiên "
              "phải tải model. Giọng OmniVoice chỉ nằm trên máy này. Muốn lấy lại dung lượng: trang OmniVoice › <b>🗑 Gỡ</b>.</p>"
            + f"<p style='color:{c['blue']}'><b>🎨 Giao diện:</b> trang <b>Cài đặt API › Giao diện</b> có 2 kiểu: "
              "<b>Cổ điển</b> (như trước) và <b>Youwee</b> (kính mờ, một màu nhấn, 6 chủ đề màu). Nút Sáng/Tối ở góc trên phải.</p>"
            + f"<p style='color:{c['orange']}'><b>⚠ Lưu ý:</b> chỉ clone giọng của bạn hoặc giọng đã được người nói cho phép; "
              "không dùng giọng clone để mạo danh hay lừa đảo.</p>"
            + f"<p style='color:{c['cyan']}'><b>🛟 Gặp lỗi?</b> Xem ô <b>Nhật ký</b> bên dưới, hoặc gửi file "
              f"<code>{html.escape(str(LOG_PATH))}</code> cho người hỗ trợ.</p></div>"
        )

    # ---------------------------------------------------------------- log
    def _log_panel(self):
        card = QFrame()
        card.setObjectName("LogCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(label("📝  Nhật ký hoạt động", role="cardTitle", accent="cyan"))
        head.addStretch()
        head.addWidget(button("📋 Sao chép", size="small", tint="blue",
                              slot=lambda: (self._flush_log(), QGuiApplication.clipboard().setText(self.log_text.toPlainText()))))
        head.addWidget(button("🧹 Xóa", size="small", tint="red", slot=lambda: self.log_text.clear()))
        self.log_toggle = button("▾ Thu gọn", size="small", tint="violet", slot=self._toggle_log)
        head.addWidget(self.log_toggle)
        lay.addLayout(head)
        self.log_text = QPlainTextEdit()
        self.log_text.setObjectName("Log")
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(3000)
        self.log_text.setMinimumHeight(48)
        lay.addWidget(self.log_text)
        return card

    def _toggle_log(self):
        show = not self.log_text.isVisible()
        self.log_text.setVisible(show)
        self.log_toggle.setText("▾ Thu gọn" if show else "▸ Mở rộng")
        if show:
            self.splitter.setSizes([max(self.splitter.height() - 150, 300), 150])
        else:
            self.splitter.setSizes([self.splitter.height() - 50, 50])

    def log(self, message: str):
        now = datetime.now().strftime("%H:%M:%S")
        m = message.lstrip()
        if m.startswith("❌"):
            color = LOG_COLORS["error"]
        elif m.startswith(("✅", "✔", "🎉")):
            color = LOG_COLORS["ok"]
        elif m.startswith(("⚠", "⏳", "⏹")):
            color = LOG_COLORS["warn"]
        elif m.startswith(("💡", "🎙", "🔌", "🧬", "📤", "🔗", "🎬", "🚀", "🔊")):
            color = LOG_COLORS["info"]
        else:
            color = None
        safe = html.escape(message).replace("\n", "<br>")
        body = f"<span style='color:{color}'>{safe}</span>" if color else safe
        self._log_lines.append(f"<span style='color:{LOG_COLORS['time']}'>[{now}]</span> {body}")
        self._log_status = message.strip().splitlines()[0][:160] if message.strip() else ""
        if not self._log_timer.isActive():       # shown together every 80 ms: a busy batch must not redraw per line
            self._log_timer.start(80)
        try:
            if self._log_file is None:
                self._log_file = open(LOG_PATH, "a", encoding="utf-8")       # stays open: opening it is the slow part
            self._log_file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")
            self._log_file.flush()
        except (OSError, ValueError):
            self._log_file = None

    def _flush_log(self):
        lines, self._log_lines = self._log_lines[-3000:], []
        if not lines:
            return
        sb = self.log_text.verticalScrollBar()
        follow = sb.value() >= sb.maximum() - 4  # reading older lines? then stay there
        self.log_text.setUpdatesEnabled(False)
        for line in lines:
            self.log_text.appendHtml(line)
        self.log_text.setUpdatesEnabled(True)
        if follow:
            sb.setValue(sb.maximum())
        self.status_label.setText(self._log_status)

    # ================================================================ theme
    def apply_theme(self, mode: str, save: bool = False):
        self.mode = mode
        try:
            arrows = make_arrow_icons(APP_DIR / "ui", mode)
        except Exception:
            arrows = {}
        style, theme = self._ui_style(), self._ui_theme()
        if style == "youwee":
            load_fonts(resource_path("assets/fonts"))
            cols = youwee_colors(mode, theme)
            self.central.set_glow(cols["bg"], cols["gradient"])
            self.app_title.set_gradient(cols["title"])
        else:
            self.central.set_glow(None)
            self.app_title.set_gradient(None)
        if hasattr(self, "ui_theme"):
            self.ui_theme.setEnabled(style == "youwee")
        QApplication.instance().setStyleSheet(build_stylesheet(mode, arrows, style, theme))
        self.theme_btn.setText("☀  Giao diện sáng" if mode == "dark" else "🌙  Giao diện tối")
        self.theme_btn.setToolTip("Chuyển giao diện Sáng / Tối")
        self.guide.setHtml(self._guide_html())
        self._update_video_color_btn()
        self._update_video_preview()
        self._recolor_tables()
        if hasattr(self, "usage_chart"):
            self.usage_chart.set_theme(mode)
            self.usage_donut.set_theme(mode)
        if save:
            self.config = self.config_store.save({"theme": mode})

    def _recolor_tables(self):
        if hasattr(self, "voice_table"):
            self.refresh_voices()
        if hasattr(self, "batch_table"):
            self._paint_all_rows()
        if hasattr(self, "queue_table"):
            self._refresh_queue()

    # ================================================================ settings
    def _load_settings(self):
        c = self.config
        self.iw_key.setText(self.secret_store.get("inworld_api_key"))
        self.iw_base.setText(c.get("inworld_base_url", "https://api.inworld.ai"))
        out = c.get("last_output_dir") or str(Path.home() / "TTS_Output")
        self.tts_output_dir.setText(out)
        self.batch_output_dir.setText(c.get("batch_output_dir") or out)
        fmt = c.get("output_format", "mp3")
        self.tts_format.set_value(fmt)
        self.batch_format.set_value(fmt)
        self.batch_threads.setValue(int(c.get("batch_threads", 2) or 2))
        self.batch_skip.setChecked(bool(c.get("batch_skip_existing", True)))
        self.batch_merge.setChecked(bool(c.get("batch_merge_all", False)))
        for box in (self.tts_timings, self.batch_timings):
            box.blockSignals(True)
            box.setChecked(bool(c.get("word_timings", True)))
            box.blockSignals(False)
        self.iw_auto_sync.blockSignals(True)
        self.iw_auto_sync.setChecked(bool(c.get("inworld_auto_sync", True)))
        self.iw_auto_sync.blockSignals(False)
        opts = {"delivery": c.get("iw_delivery"), "enhance": c.get("iw_enhance"), "instruction": c.get("iw_instruction")}
        for key in ("tts", "batch"):
            self._set_iw_options(key, opts)
        self.batch_rows.blockSignals(True)
        self.batch_rows.setText(c.get("batch_rows", "") or "")
        self.batch_rows.blockSignals(False)
        if c.get("video_size") in VIDEO_SIZES:
            self.video_size.setCurrentText(c["video_size"])
        self.video_color = c.get("video_color", "#101828") or "#101828"
        self._set_video_image(c.get("video_image", ""), save=False)
        self._update_video_color_btn()

    def save_settings(self):
        saved = self.secret_store.set("inworld_api_key", self.iw_key.text())
        self.config = self.config_store.save({
            "inworld_base_url": self.iw_base.text().strip() or "https://api.inworld.ai",
        })
        self._refresh_chips()
        if saved:
            self.log("✅ Đã lưu cài đặt và API key.")
            QMessageBox.information(self, "Đã lưu", "✅ Đã lưu cài đặt.\nAPI key được cất an toàn trong Windows Credential Manager.")
        else:
            self.log("⚠ Đã lưu cài đặt, nhưng không cất được API key vào keyring (chỉ giữ trong phiên này).")
            QMessageBox.warning(self, "Đã lưu một phần",
                                "Cài đặt đã lưu, nhưng keyring không khả dụng trên máy này.\n"
                                "API key chỉ được giữ đến khi đóng app.")

    def _secrets(self):
        return {"inworld_api_key": self.iw_key.text().strip() or self.secret_store.get("inworld_api_key")}

    def _timings_box(self, short: bool = False) -> QCheckBox:
        box = QCheckBox("⏱ Ghi mốc từng từ (cho CapCut)" if short else
                        "⏱ Ghi mốc thời gian từng từ vào MP3 (cho CapCut Draft Studio)")
        box.setToolTip("CapCut Draft Studio đọc mốc này để đồ họa chữ hiện đúng lúc giọng nói tới.\n"
                       "Inworld: máy chủ trả sẵn, không tốn thêm phí.\n"
                       "OmniVoice: Whisper nghe lại file vừa tạo (chậm thêm vài giây mỗi file; "
                       "lần đầu tải model ~1,6 GB).\nMốc nằm ngay trong file MP3 — chép MP3 đi đâu cũng mang theo.")
        box.setChecked(bool(self.config.get("word_timings", True)))
        box.toggled.connect(self._set_timings)
        return box

    def _set_timings(self, on: bool) -> None:
        self.config = self.config_store.save({"word_timings": bool(on)})
        for box in (getattr(self, "tts_timings", None), getattr(self, "batch_timings", None)):
            if box is not None and box.isChecked() != bool(on):
                box.blockSignals(True)
                box.setChecked(bool(on))
                box.blockSignals(False)

    def _live_config(self) -> dict:
        cfg = dict(self.config)
        cfg["inworld_base_url"] = self.iw_base.text().strip() or "https://api.inworld.ai"
        cfg["_lexicon"] = [dict(e) for e in self.lexicon]        # a snapshot: edits do not change a running job
        return cfg

    def _refresh_chips(self):
        s = self._secrets()
        self.chip_inworld.setText(("🟢" if s["inworld_api_key"] else "⚪") + " Inworld")
        self.chip_inworld.setToolTip("Đã có API key Inworld" if s["inworld_api_key"] else "Chưa có API key Inworld")
        self._refresh_omni()
        ff = find_ffmpeg()
        self.chip_ffmpeg.setText(("🟢" if ff else "🔴") + " ffmpeg")
        self.chip_ffmpeg.setToolTip(ff or "Không tìm thấy ffmpeg — không tạo được MP4")
        if hasattr(self, "ffmpeg_label"):
            if ff:
                self.ffmpeg_label.setText(f"✅ Đã sẵn sàng tạo video.\n{ff}")
            else:
                self.ffmpeg_label.setText("❌ Không tìm thấy ffmpeg. Chạy lại install.bat (tự cài imageio-ffmpeg) "
                                          "hoặc chép ffmpeg.exe vào cùng thư mục với ứng dụng.")

    def test_connection(self, provider: str = "Inworld"):
        out, btn = self.iw_test_result, self.iw_test
        out.setText("⏳ Đang kết nối…")
        btn.setEnabled(False)
        secrets, cfg = self._secrets(), self._live_config()

        def job(log, cancelled, progress):
            return build_provider(provider, secrets, cfg).list_voices()

        def ok(voices):
            mine = sum(1 for v in voices if v["kind"] == "Của tôi")
            out.setText(f"✅ Kết nối thành công • {mine} giọng của bạn • {len(voices) - mine} giọng hệ thống.")
            out.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['ok']}")
            self.log(f"✅ {provider}: key hợp lệ ({mine} giọng clone).")

        def bad(err):
            out.setText("❌ " + err)
            out.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']}")
            self.log(f"❌ {provider}: kiểm tra kết nối thất bại — {err}")

        self._run(job, ok, bad, finished=lambda: btn.setEnabled(True))

    # ================================================================ helpers
    def _run(self, fn, on_done, on_fail, *, progress=None, finished=None) -> FuncWorker:
        w = FuncWorker(fn, self)
        w.log.connect(self.log)
        w.done.connect(on_done)
        w.failed.connect(on_fail)
        if progress:
            w.progress.connect(progress)

        def _fin():
            self.workers.discard(w)
            if finished:
                finished()

        w.finished.connect(_fin)
        self.workers.add(w)
        w.start()
        return w

    def _pick_folder(self, target: QLineEdit):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu", target.text() or str(Path.home()))
        if folder:
            target.setText(folder)

    def open_folder(self, folder: str):
        if not folder:
            return
        p = Path(folder)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.warning(self, "Thư mục", f"Không mở được thư mục:\n{exc}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))

    def open_path(self, path: str):
        if path and Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))
        else:
            self.log("⚠ Chưa có file để mở.")

    def _video_settings(self) -> dict:
        return {"image": self.video_image.text().strip(), "size": VIDEO_SIZES[self.video_size.currentText()],
                "color": self.video_color}

    def _format_changed(self, fmt: str):
        for row in (self.tts_format, self.batch_format):
            if row.value() != fmt:
                row.set_value(fmt)
        self.config = self.config_store.save({"output_format": fmt})
        if fmt in ("mp4", "both") and not find_ffmpeg():
            self.log("⚠ Không tìm thấy ffmpeg — sẽ không tạo được MP4. Xem trang 🎬 Video MP4.")

    # ================================================================ voices
    def refresh_voices(self):
        voices = self.voice_store.list()
        sc = STATUS_COLORS[self.mode]
        self.voice_table.setRowCount(len(voices))
        for r, v in enumerate(voices):
            prov = v.get("provider", "")
            vals = [v.get("local_name", ""), prov, v.get("provider_voice_id", ""),
                    language_label(prov, v.get("language")), (v.get("created_at", "") or "").replace("T", " ")[:16]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, v.get("uid"))
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if c == 1:
                    acc = ACCENTS[PROVIDER_ACCENT.get(prov, "blue")]
                    it.setForeground(QColor(acc[1] if self.mode == "dark" else acc[2]))
                    it.setText(f"{PROVIDER_ICON.get(prov, '❔')} {prov}")
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if c == 2:
                    it.setForeground(QColor(sc["pending"]))
                    it.setToolTip(str(val))
                self.voice_table.setItem(r, c, it)
        self.voice_empty.setVisible(not voices)
        self.voice_count_badge.setText(str(len(voices)))
        for combo in (self.tts_voice, self.batch_voice):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if not voices:
                combo.addItem("— Chưa có giọng: hãy Clone, thiết kế hoặc lấy từ tài khoản —", None)
            for v in voices:
                icon = PROVIDER_ICON.get(v.get("provider"), "❔")
                combo.addItem(f"{icon}  {v.get('local_name')}   ·   {v.get('provider')}", v.get("uid"))
            idx = combo.findData(current) if current else -1
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)
        self._voice_changed(self.tts_voice, self.tts_model, self.tts_speed, self.tts_voice_info)
        self._voice_changed(self.batch_voice, self.batch_model, self.batch_speed, self.batch_voice_info)
        if hasattr(self, "chip_voices"):
            self.chip_voices.setText(f"🎤 {len(voices)} giọng")

    def _voice_changed(self, combo, model_combo, speed, info):
        voice = self._voice_from_combo(combo)
        prev_model = model_combo.currentText()
        model_combo.clear()
        if not voice:
            info.setText("")
            speed.setEnabled(False)
            model_combo.setEnabled(False)
            self._sync_iw_options("tts" if combo is self.tts_voice else "batch")
            return
        prov = voice.get("provider", "Inworld")
        model_combo.setEnabled(True)
        speed.setEnabled(True)
        models = MODELS.get(prov, [])
        model_combo.addItems(models)
        saved = self.config.get(f"model_{prov}")
        pick = next((m for m in (prev_model, saved) if m and m in models), None)
        if not pick and prov in FREE_PROVIDERS and saved:
            pick = saved                      # a checkpoint folder / another repo typed by the user
        if pick:
            model_combo.setCurrentText(pick)
        lo, hi = SPEED_RANGE.get(prov, (0.5, 2.0))
        speed.setRange(lo, hi)
        speed.setValue(float(self.config.get(f"speed_{prov}", 1.0)))
        free = "   •   🆓 miễn phí" if prov in FREE_PROVIDERS else ""
        info.setText(f"🌐 {language_label(prov, voice.get('language'))}   •   ⚡ tốc độ {lo}–{hi}×{free}")
        tip = "Voice ID: " + voice.get("provider_voice_id", "")
        if voice.get("instruct"):
            tip += "\nInstruct: " + voice["instruct"]
        if voice.get("ref_text"):
            tip += "\nLời thoại mẫu: " + voice["ref_text"][:200]
        info.setToolTip(tip)
        model_combo.setToolTip("Tên model trên HuggingFace hoặc đường dẫn thư mục checkpoint trên máy."
                               if prov in FREE_PROVIDERS else "")
        self._sync_iw_options("tts" if combo is self.tts_voice else "batch")

    def _voice_from_combo(self, combo):
        uid = combo.currentData()
        return self.voice_store.get(uid) if uid else None

    def _selected_voice(self) -> dict | None:
        row = self.voice_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Chọn giọng", "Hãy bấm chọn một giọng trong bảng trước.")
            return None
        it = self.voice_table.item(row, 0)
        return self.voice_store.get(it.data(Qt.ItemDataRole.UserRole)) if it else None

    def use_selected_voice(self):
        v = self._selected_voice()
        if not v:
            return
        for combo in (self.tts_voice, self.batch_voice):
            idx = combo.findData(v["uid"])
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self.go(PAGE_TTS)
        self.tts_text.setFocus()

    def rename_selected_voice(self):
        v = self._selected_voice()
        if not v:
            return
        name, ok = QInputDialog.getText(self, "Đổi tên giọng", "Tên mới:", text=v.get("local_name", ""))
        if ok and name.strip():
            self.voice_store.update(v["uid"], {"local_name": name.strip()})
            self.refresh_voices()

    def copy_selected_voice_id(self):
        v = self._selected_voice()
        if v:
            QGuiApplication.clipboard().setText(v.get("provider_voice_id", ""))
            self.log(f"📋 Đã sao chép Voice ID: {v.get('provider_voice_id')}")

    def remove_selected_voice(self):
        v = self._selected_voice()
        if not v:
            return
        local = v.get("provider") in FREE_PROVIDERS
        note = ("Giọng OmniVoice chỉ nằm trên máy này nên sẽ bị xóa hẳn, không lấy lại được." if local else
                "Giọng trên tài khoản Inworld KHÔNG bị xóa, có thể lấy lại bằng ☁ Duyệt giọng Inworld.")
        if QMessageBox.question(
            self, "Xóa giọng", f"Xóa “{v.get('local_name')}” khỏi thư viện trong app?\n\n{note}",
        ) == QMessageBox.StandardButton.Yes:
            self.voice_store.remove(v["uid"])
            if local:
                omni.delete_voice(v.get("provider_voice_id", ""))
            self.refresh_voices()
            self.log(f"🗑 Đã xóa khỏi thư viện: {v.get('local_name')}")

    def _add_voice(self, provider, voice_id, name, language, extra=None) -> bool:
        if self.voice_store.exists(provider, voice_id):
            return False
        now = datetime.now().isoformat(timespec="seconds")
        voice = {"uid": str(uuid.uuid4()), "local_name": name, "provider": provider,
                 "provider_voice_id": voice_id, "language": language, "created_at": now}
        voice.update(extra or {})
        self.voice_store.add(voice)
        return True

    def add_voice_manual(self):
        from dialogs import AddVoiceDialog

        dlg = AddVoiceDialog(self)
        if dlg.exec():
            v = dlg.result_voice()
            if self._add_voice(v["provider"], v["provider_voice_id"], v["local_name"], v["language"]):
                self.refresh_voices()
                self.log(f"✅ Đã thêm giọng: {v['local_name']} ({v['provider']})")
            else:
                QMessageBox.information(self, "Đã có", "Voice ID này đã có trong thư viện.")

    def import_voices(self, provider: str, kind: str = "Của tôi"):
        from dialogs import ImportVoicesDialog

        secrets = self._secrets()
        if not self._provider_ready(provider):
            return
        existing = {v.get("provider_voice_id") for v in self.voice_store.list() if v.get("provider") == provider}

        def preview(v):
            self._preview_voice(provider, v["voice_id"], v["name"], v.get("language", ""),
                                f"{provider}_{v['voice_id']}"[:80])

        dlg = ImportVoicesDialog(provider, secrets, self._live_config(), existing, self, kind=kind, preview=preview)
        if dlg.exec():
            added = 0
            for v in dlg.selected():
                if self._add_voice(provider, v["voice_id"], v["name"], v.get("language", ""), {"imported": True}):
                    added += 1
            self.refresh_voices()
            if added:
                self.log(f"✅ Đã thêm {added} giọng từ tài khoản {provider}.")
            if dlg.use_now:
                self.use_voice_id(provider, dlg.use_now["voice_id"])

    def use_voice_id(self, provider: str, voice_id: str, switch: bool = True):
        """Select a library voice (by provider id) on the TTS and batch pages."""
        uid = next((v["uid"] for v in self.voice_store.list()
                    if v.get("provider") == provider and v.get("provider_voice_id") == voice_id), None)
        if not uid:
            return
        for combo in (self.tts_voice, self.batch_voice):
            idx = combo.findData(uid)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        name = self.voice_store.get(uid).get("local_name", voice_id)
        self.log(f"🎤 Đã chọn giọng: {name}")
        if switch and self.stack.currentIndex() not in (PAGE_TTS, PAGE_BATCH):
            self.go(PAGE_TTS)

    def sync_inworld_voices(self, silent: bool = False):
        """Add every voice the user owns on Inworld that the library does not have yet."""
        secrets = self._secrets()
        if not secrets["inworld_api_key"]:
            if not silent:
                self.go(PAGE_SETTINGS)
                QMessageBox.warning(self, "Thiếu API key", "Hãy nhập API key Inworld ở trang Cài đặt trước.")
            return
        cfg = self._live_config()
        if not silent:
            self.log("🔄 Đang đồng bộ giọng từ Inworld…")

        def job(log, cancelled, progress):
            return build_provider("Inworld", secrets, cfg).list_voices()

        def ok(voices):
            added = [v for v in voices if v.get("kind") == "Của tôi"
                     and self._add_voice("Inworld", v["voice_id"], v["name"], v.get("language", ""),
                                         {"imported": True, "synced": True})]
            if added:
                self.refresh_voices()
                self.log(f"🔄 Đồng bộ Inworld: thêm {len(added)} giọng mới — " + ", ".join(v["name"] for v in added[:8])
                         + ("…" if len(added) > 8 else ""))
            elif not silent:
                self.log("🔄 Đồng bộ Inworld: thư viện đã có đủ giọng của bạn.")
            if not silent:
                mine = sum(1 for v in voices if v.get("kind") == "Của tôi")
                QMessageBox.information(self, "Đồng bộ Inworld",
                                        f"Tài khoản có {mine} giọng của bạn.\nĐã thêm mới: {len(added)}.")

        def bad(err):
            self.log(("⚠ Tự đồng bộ Inworld không thành công: " if silent else "❌ Đồng bộ Inworld lỗi: ") + err)
            if not silent:
                QMessageBox.critical(self, "Đồng bộ Inworld", err)

        self._run(job, ok, bad)

    def preview_selected_voice(self):
        v = self._selected_voice()
        if not v:
            return
        prov = v["provider"]
        self._preview_voice(prov, v["provider_voice_id"], v.get("local_name", ""), v.get("language", ""),
                            f"{safe_filename(v.get('local_name', 'voice'))}_{v['uid'][:6]}")

    def _preview_voice(self, prov: str, voice_id: str, name: str, language: str, stem: str, *, text: str = "",
                       lexicon: list | None = None):
        if not self._provider_ready(prov):
            return
        lang = (language or "").lower()
        own_text = bool(text)
        text = text or PREVIEW_TEXT.get("en" if lang == "english" else lang[:2], PREVIEW_TEXT["vi"])
        out = APP_DIR / "preview" / f"{safe_filename(stem)}.mp3"
        out.parent.mkdir(parents=True, exist_ok=True)
        secrets, cfg = self._secrets(), self._live_config()
        cfg["word_timings"] = False
        if lexicon is not None:
            cfg["_lexicon"] = lexicon
        if prov in FREE_PROVIDERS:
            model = self._model_for(prov)
            voice = next((v for v in self.voice_store.list() if v.get("provider") == prov
                          and v.get("provider_voice_id") == voice_id), None)
            options = {**self._voice_options(voice or {"provider": prov}), "duration": 0.0}
            if not own_text and lang[:2] not in ("", *PREVIEW_TEXT):
                language = ""                 # the preview sentence is Vietnamese: let the model detect it
        else:
            model = self._model_for(prov)
            options = {k: self.config.get(f"iw_{k}") for k in ("delivery", "enhance", "instruction")}
        self.log(f"▶ Đang tạo câu nghe thử cho “{name}” ({model})…")

        def job(log, cancelled, progress):
            p = build_provider(prov, secrets, cfg, log=log)
            p.synthesize(text, voice_id, str(out), model=model, language=language, options=options)
            return str(out), p.chars_used

        def ok(res):
            path, chars = res
            self._record_usage(prov, model, chars)
            self.log(f"✅ Nghe thử: {path}")
            self.open_path(path)

        self._run(job, ok, lambda e: (self.log("❌ Nghe thử lỗi: " + e),
                                      QMessageBox.critical(self, "Nghe thử thất bại", e)))

    # ================================================================ clone
    def _clone_provider_changed(self, provider):
        self.clone_language.clear()
        for lbl, code in LANGUAGES[provider]:
            self.clone_language.addItem(lbl, code)
        default = "vi-VN" if provider == "Inworld" else "vi"
        idx = self.clone_language.findData(default)
        if idx >= 0:
            self.clone_language.setCurrentIndex(idx)
        self.clone_rules.setText("ℹ " + sample_hint(provider))
        local = provider in FREE_PROVIDERS
        vox = provider == "VoxCPM2"
        self.clone_ref_text.setPlaceholderText("Chép đúng từng chữ → giống nhất • trống = chỉ mượn chất giọng" if vox
                                               else "Đúng từng chữ trong mẫu • trống = máy tự chép")
        self.clone_instruct.setPlaceholderText("Phong cách bằng tiếng Anh (tuỳ chọn): calm, slow storytelling" if vox
                                               else "Instruct (tuỳ chọn), ví dụ: female, low pitch")
        self.clone_instruct.setToolTip(
            "Tả cách đọc bằng tiếng Anh. Khi có phong cách, VoxCPM2 chỉ mượn chất giọng của mẫu và bỏ qua lời thoại mẫu."
            if vox else "Mô tả kèm theo giọng (giới tính, độ tuổi, cao độ, giọng địa phương…) bằng từ khoá của OmniVoice. "
                        "Khớp với file mẫu thì clone ổn định hơn; thường để trống.")
        self.clone_ov_box.setVisible(local)
        self.clone_denoise.setVisible(not local)
        if self.clone_sample.text().strip():
            self._validate_sample()

    def _validate_sample(self) -> bool:
        path = self.clone_sample.text().strip().strip('"')
        if not path:
            return False
        ok, msg = validate_voice_sample(path, self.clone_provider.value())
        sc = STATUS_COLORS[self.mode]
        color = sc["error"] if not ok else (sc["warn"] if msg.startswith("⚠") else sc["ok"])
        self.clone_sample_info.setText(msg if ok else "❌ " + msg)
        self.clone_sample_info.setStyleSheet(f"color:{color}; font-weight:600;")
        return ok

    def _browse_clone_sample(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file giọng mẫu", "", "Audio (*.wav *.mp3 *.m4a *.flac *.ogg *.webm)")
        if path:
            self.clone_sample.setText(path)
            if not self.clone_name.text().strip():
                self.clone_name.setText(Path(path).stem[:40])
            self._validate_sample()

    def start_clone(self):
        provider = self.clone_provider.value()
        sample = self.clone_sample.text().strip().strip('"')
        name = self.clone_name.text().strip()
        lang = self.clone_language.currentData() or ""
        if not sample:
            QMessageBox.warning(self, "Thiếu file mẫu", "Hãy chọn file giọng mẫu (bước ②).")
            return
        if not self._validate_sample():
            QMessageBox.warning(self, "File mẫu chưa đạt", self.clone_sample_info.text())
            return
        if not name:
            QMessageBox.warning(self, "Thiếu tên", "Hãy đặt tên cho giọng (bước ③).")
            self.clone_name.setFocus()
            return
        if not self.clone_consent.isChecked():
            QMessageBox.warning(self, "Xác nhận quyền sử dụng",
                                "Bạn cần tích ô xác nhận có quyền sử dụng giọng mẫu trước khi clone.")
            return
        secrets = self._secrets()
        if not self._provider_ready(provider):
            return
        self.config = self.config_store.save({"last_provider": provider})
        cfg = self._live_config()
        denoise = self.clone_denoise.isChecked()
        local = provider in FREE_PROVIDERS
        ref_text = self.clone_ref_text.toPlainText().strip() if local else ""
        instruct = self.clone_instruct.text().strip() if local else ""
        if provider == "OmniVoice" and omni.check_instruct(instruct):
            QMessageBox.warning(self, "Instruct chưa hợp lệ", omni.check_instruct(instruct))
            self.clone_instruct.setFocus()
            return
        ov_model = self._model_for(provider)
        self.clone_button.setEnabled(False)
        self.clone_button.setText("⏳   Đang clone… (có thể mất 10–60 giây)")
        self.clone_busy.show()
        self.log(f"🧬 Bắt đầu clone “{name}” bằng {provider}…")

        def job(log, cancelled, progress):
            p = build_provider(provider, secrets, cfg, log=log, cancel=cancelled)
            if local:
                vid = p.clone_voice(sample, name, lang, ref_text=ref_text, model=ov_model)
                return vid, {"ov_kind": "clone", "instruct": instruct, "ref_text": p.last_ref_text}
            return p.clone_voice(sample, name, lang, denoise=denoise), {}

        def ok(res):
            voice_id, extra = res
            self._add_voice(provider, voice_id, name, lang, {
                "sample_file": Path(sample).name,
                "consent_confirmed_at": datetime.now().isoformat(timespec="seconds"), **extra})
            self.refresh_voices()
            for combo in (self.tts_voice, self.batch_voice):
                combo.setCurrentIndex(max(0, combo.count() - 1))
            self.voice_table.selectRow(self.voice_table.rowCount() - 1)
            self.log(f"✅ Clone thành công: {name} → {voice_id}")
            note = (f"\nLời thoại mẫu: {extra['ref_text'][:160]}" if extra.get("ref_text") else "")
            if QMessageBox.question(self, "🎉 Clone thành công",
                                    f"Đã tạo giọng “{name}”.\nVoice ID: {voice_id}{note}\n\nNghe thử giọng ngay bây giờ?"
                                    ) == QMessageBox.StandardButton.Yes:
                self.preview_selected_voice()

        def bad(err):
            self.log("❌ Clone thất bại: " + err)
            QMessageBox.critical(self, "Clone thất bại", err)

        def fin():
            self.clone_button.setEnabled(True)
            self.clone_button.setText("🧬   Bắt đầu Clone giọng")
            self.clone_busy.hide()

        self.clone_worker = self._run(job, ok, bad, finished=fin)

    def transcribe_sample(self):
        """Let Whisper write the transcript of the sample so the user can check it."""
        prov = self.clone_provider.value()
        sample = self.clone_sample.text().strip().strip('"')
        if not sample or not Path(sample).is_file():
            QMessageBox.warning(self, "Thiếu file mẫu", "Hãy chọn file giọng mẫu (bước ②) trước.")
            return
        if not self._provider_ready(prov):
            return
        cfg, model = dict(self.config), self._model_for(prov)
        self.clone_transcribe.setEnabled(False)
        self.log("📝 Đang chép lời thoại của file mẫu (lần đầu phải tải model Whisper ~1,6 GB)…")

        def job(log, cancelled, progress):
            return build_provider(prov, {}, cfg, log=log, cancel=cancelled).transcribe(sample, model=model)

        def ok(text):
            self.clone_ref_text.setPlainText(text)
            self.log("✅ Đã chép lời thoại — hãy đọc lại và sửa nếu máy nghe sai.")

        self._run(job, ok, lambda e: (self.log("❌ Chép lời thoại lỗi: " + e),
                                      "Đã dừng" in e or QMessageBox.critical(self, "Chép lời thoại thất bại", e[:1500])),
                  finished=lambda: self.clone_transcribe.setEnabled(True))

    # ================================================================ tts
    def _update_counter(self):
        now = time.monotonic()
        if self.tts_text.document().characterCount() > 4000 and now < self._count_next:
            if not self._count_timer.isActive():     # long text: count at most a few times per second while typing
                self._count_timer.start(250)
            return
        self._count_next = now + 0.25
        text = self.tts_text.toPlainText()
        n = len(text.strip())
        voice = self._voice_from_combo(self.tts_voice) if hasattr(self, "tts_voice") else None
        limit = {"OmniVoice": 500, "VoxCPM2": 400}.get((voice or {}).get("provider"), 1800)
        parts = len(split_text(text, limit)) if n else 0
        secs = n / 14.0
        line = (f"🔤 {n:,} ký tự   •   🧩 {parts} đoạn   •   ⏱ ước tính ~{fmt_duration(secs)}"
                .replace(",", "."))
        if voice and voice.get("provider") == "Inworld" and hasattr(self, "tts_usage"):
            model = self.tts_model.currentText().strip() or MODELS["Inworld"][0]
            d = self._usage_data()
            if n:
                cost = usage.fmt_usd(usage.cost_of(n, model, d["plan"]))
                line += f"   •   💵 {'' if cost.startswith('<') else '~'}{cost}"
            su = usage.summary(d, model)
            if su["budget"] > 0:
                self.tts_usage.setText(f"💳 Inworld còn {usage.fmt_usd(su['remaining'])} ({su['left_pct']:.0f}%)  •  "
                                       f"~{usage.fmt_int(su['chars_left'])} ký tự với {model}")
            else:
                self.tts_usage.setText(f"💳 Đã dùng {usage.fmt_usd(su['spent_after'])} "
                                       f"({usage.fmt_int(su['chars_after'])} ký tự)  •  "
                                       "đồng bộ số dư ở 📈 Mức dùng để xem % còn lại")
            self.tts_usage.show()
        elif voice and voice.get("provider") in FREE_PROVIDERS and hasattr(self, "tts_usage"):
            self.tts_usage.setText(f"🆓 {voice['provider']}: miễn phí • " + (f"bộ máy {omni.ENGINE.device}" if omni.ENGINE.device
                                                               else "bộ máy tự bật ở lần đọc đầu"))
            self.tts_usage.show()
        elif hasattr(self, "tts_usage"):
            self.tts_usage.hide()
        self.tts_counter.setText(line)

    @staticmethod
    def _opts_text(options: dict) -> str:
        if not options:
            return ""
        if "num_step" in options:              # OmniVoice / VoxCPM2
            out = f", {options['num_step']} bước"
            if float(options.get("duration") or 0) > 0:
                out += f", ép {options['duration']:g}s"
            elif options.get("pause_enabled"):
                out += f", nghỉ “,” {options['pause_comma']:g}s “.” {options['pause_period']:g}s"
            if options.get("instruct"):
                out += f", instruct “{options['instruct'][:40]}”"
            return out
        label_of = {code: text.split(" ", 1)[-1] for code, text, _t in DELIVERY}
        out = f", {label_of.get(options.get('delivery') or 'BALANCED', 'Cân bằng')}"
        if options.get("enhance"):
            out += ", khử nhiễu"
        if options.get("instruction"):
            out += f", chỉ dẫn “{options['instruction'][:40]}”"
        return out

    def _paste_text(self):
        t = QGuiApplication.clipboard().text()
        if t:
            self.tts_text.insertPlainText(t)

    def _open_txt(self):
        path, _ = QFileDialog.getOpenFileName(self, "Mở file văn bản", "", "Văn bản (*.txt *.md);;Tất cả (*.*)")
        if not path:
            return
        for enc in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
            try:
                self.tts_text.setPlainText(Path(path).read_text(encoding=enc))
                if not self.tts_filename.text().strip():
                    self.tts_filename.setText(Path(path).stem)
                return
            except (UnicodeError, ValueError):
                continue

    def start_tts(self):
        voice = self._voice_from_combo(self.tts_voice)
        if not voice:
            QMessageBox.warning(self, "Chưa có giọng", "Hãy clone hoặc thêm một giọng trước (trang 🧬 Clone giọng).")
            return
        text = self.tts_text.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "Chưa có nội dung", "Hãy nhập nội dung cần đọc.")
            self.tts_text.setFocus()
            return
        outdir = self.tts_output_dir.text().strip()
        if not outdir:
            QMessageBox.warning(self, "Thiếu thư mục", "Hãy chọn thư mục lưu file.")
            return
        try:
            Path(outdir).mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.critical(self, "Thư mục lỗi", f"Không tạo được thư mục:\n{exc}")
            return
        fmt = self.tts_format.value()
        if fmt in ("mp4", "both") and not find_ffmpeg():
            QMessageBox.critical(self, "Thiếu ffmpeg", "Không tìm thấy ffmpeg nên chưa tạo được MP4. Xem trang 🎬 Video MP4.")
            return
        prov = voice["provider"]
        secrets = self._secrets()
        if not self._provider_ready(prov):
            return
        stem = self.tts_filename.text().strip() or f"tts_{datetime.now():%Y%m%d_%H%M%S}"
        stem = unique_stem(outdir, stem, exts_for(fmt))
        model = self.tts_model.currentText().strip() or MODELS[prov][0]
        speed = self.tts_speed.value()
        self.config = self.config_store.save({"last_output_dir": outdir, f"model_{prov}": model,
                                              f"speed_{prov}": speed})
        cfg, video = self._live_config(), self._video_settings()
        options = self._voice_options(voice, "tts", model)
        if prov == "Inworld":
            self._save_iw_options("tts")
        elif int(options.get("seed") or 0) <= 0:
            options["seed"] = random.randrange(1, 2 ** 31)       # known, so the log can say how to get it again
        partial: list[int] = []

        self.tts_generate.setEnabled(False)
        self.tts_generate.setText("⏳   Đang tạo…")
        self.tts_stop.setEnabled(True)
        self.tts_progress.setValue(0)
        self.tts_result.setText("")
        self.log(f"🔊 Tạo giọng đọc “{stem}” bằng {voice.get('local_name')} ({prov}, {model}, {speed:.2f}×"
                 f"{self._opts_text(options)}) — {len(text)} ký tự")

        def job(log, cancelled, progress):
            p = build_provider(prov, secrets, cfg, log=log, cancel=cancelled)
            try:
                return produce_outputs(provider=p, text=text, voice=voice, model=model, speed=speed, out_dir=outdir,
                                       name=stem, fmt=fmt, video=video, log=log, cancelled=cancelled,
                                       progress=progress, options=options, config=cfg)
            except BaseException as exc:
                partial.append(int(getattr(exc, "chars_billed", 0) or 0))
                raise

        def ok(res):
            self._record_usage(prov, model, res.get("chars", 0))
            files = [p for p in (res["mp3"], res["mp4"]) if p]
            self.last_outputs = files
            dur = res["seconds"]
            names = "  +  ".join(Path(f).name for f in files)
            notes = res.get("warnings") or []
            self.tts_result.setText(f"✅ Đã tạo: {names}   •   ⏱ {fmt_duration(dur)}\n📁 {outdir}"
                                    + (f"\n⚠ Nên nghe lại: {'; '.join(notes)}" if notes else ""))
            self.tts_result.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['warn' if notes else 'ok']}; font-weight:600;")
            self.tts_open_file.setEnabled(True)
            self.tts_progress.setValue(100)
            self.log(f"✅ Đã tạo: {names} ({fmt_duration(dur)})" + (f"  🎲 {options['seed']}" if options.get("seed") else ""))
            if notes:
                self.log("⚠ Nên nghe lại: " + "; ".join(notes))

        def bad(err):
            self._record_usage(prov, model, sum(partial))
            self.tts_progress.setValue(0)
            self.tts_result.setText("❌ " + err)
            self.tts_result.setStyleSheet(f"color:{STATUS_COLORS[self.mode]['error']}; font-weight:600;")
            self.log("❌ Tạo giọng đọc lỗi: " + err)
            if "Đã dừng" not in err:
                QMessageBox.critical(self, "Tạo giọng đọc thất bại", err)

        def fin():
            self.tts_generate.setEnabled(True)
            self.tts_generate.setText("🔊   Tạo giọng đọc")
            self.tts_stop.setEnabled(False)

        self.tts_worker = self._run(job, ok, bad, progress=self.tts_progress.setValue, finished=fin)

    def stop_tts(self):
        if self.tts_worker and self.tts_worker.isRunning():
            self.tts_worker.cancel()
            self.tts_stop.setEnabled(False)
            self.log("⏹ Đang dừng…")

    def _open_last_output(self):
        if self.last_outputs:
            self.open_path(self.last_outputs[-1])

    # ================================================================ batch
    def select_batch_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file Excel", "", "Excel (*.xlsx *.xlsm)")
        if path:
            self._open_batch_file(path)

    def _reload_batch_file(self):
        if self.batch_path:
            self._open_batch_file(self.batch_path, keep_sheet=True)

    def _open_batch_file(self, path: str, keep_sheet: bool = False):
        prev_sheet = self.batch_sheet.currentText()
        prev_cols = [c.currentText() for c in self._batch_cols()] if keep_sheet else None
        self.batch_path = path
        self.batch_file.setText(path)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            book = excel_io.Workbook(path)
            sheet = prev_sheet if keep_sheet and prev_sheet in book.names else book.names[0]
            book.rows(sheet)                     # the slow part, once; columns are then switched from memory
        except PermissionError:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Không đọc được Excel", "File đang được mở/khóa bởi chương trình khác. Hãy đóng Excel rồi thử lại.")
            return
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Không đọc được Excel", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self.batch_book = book
        self.batch_sheet.blockSignals(True)
        self.batch_sheet.clear()
        self.batch_sheet.addItems(book.names)
        self.batch_sheet.setCurrentText(sheet)
        self.batch_sheet.blockSignals(False)
        self._batch_sheet_changed(sheet, prev_cols)
        self.log(f"📗 Đã mở Excel: {Path(path).name} ({len(book.names)} sheet)")

    def _batch_cols(self) -> tuple:
        return self.batch_text_col, self.batch_name_col, self.batch_voice_col, self.batch_speed_col

    def _batch_sheet_changed(self, sheet, keep: list[str] | None = None):
        """Fill the column boxes and guess the right ones; `keep` = the texts chosen before a reload."""
        cols = self._batch_cols()
        for c in cols:
            c.blockSignals(True)
            c.clear()
        try:
            if not self.batch_path or not sheet or not self.batch_book:
                return
            rows = self.batch_book.rows(sheet)
            headers = self.batch_book.headers(sheet)
            self.batch_name_col.addItem("🔢 Tự đánh số (0001, 0002, …)", 0)
            self.batch_voice_col.addItem("— Không dùng (1 giọng cho cả file) —", 0)
            self.batch_speed_col.addItem("— Không dùng —", 0)
            for idx, h in enumerate(headers, 1):
                col = chr(64 + idx) if idx <= 26 else f"#{idx}"
                lbl = f"{col}: {h}" if h else f"Cột {col}"
                for c in cols:
                    c.addItem(lbl, idx)
            lower = [h.lower() for h in headers]

            def pick(combo, cands, offset):
                for cand in cands:
                    for i, h in enumerate(lower):
                        if h == cand:
                            combo.setCurrentIndex(i + offset)
                            return True
                for cand in cands:
                    for i, h in enumerate(lower):
                        if cand in h:
                            combo.setCurrentIndex(i + offset)
                            return True
                return False

            if not pick(self.batch_text_col, ("text", "nội dung", "noi dung", "content", "văn bản", "van ban",
                                              "script", "kịch bản", "tts", "lời thoại"), 0):
                # choose the column with the longest header-free guess: last column
                self.batch_text_col.setCurrentIndex(max(0, len(headers) - 1))
            if not pick(self.batch_name_col, ("filename", "file name", "tên file", "ten file", "file", "stt",
                                              "id", "name", "tên", "title"), 1):
                self.batch_name_col.setCurrentIndex(0)
            if self.batch_name_col.currentData() == self.batch_text_col.currentData():
                self.batch_name_col.setCurrentIndex(0)
            # voice / speed columns: only when the header says so AND every value makes sense, so that files which
            # happen to have such a column keep working as before
            voices = self.voice_store.list()
            for i, h in enumerate(lower, 1):
                if h in excel_io.VOICE_HEADERS and not self.batch_voice_col.currentData():
                    names = excel_io.column_values(rows, i)
                    if names and all(excel_io.find_voice(n, voices) for n in names):
                        self.batch_voice_col.setCurrentIndex(i)
                if h in excel_io.SPEED_HEADERS and not self.batch_speed_col.currentData():
                    try:
                        if any(excel_io.parse_speed(v) for v in excel_io.column_values(rows, i)):
                            self.batch_speed_col.setCurrentIndex(i)
                    except ValueError:
                        pass
            for c, text in zip(cols, keep or []):
                if c.findText(text) >= 0:
                    c.setCurrentText(text)
        except Exception as exc:
            self.log(f"❌ Lỗi đọc tiêu đề Excel: {exc}")
        finally:
            for c in cols:
                c.blockSignals(False)
        self._batch_load_tasks()

    def _read_batch_tasks(self) -> list[dict]:
        if not self.batch_path:
            raise RuntimeError("Chưa chọn file Excel.")
        if not self.batch_text_col.currentData():
            raise RuntimeError("Chưa chọn cột nội dung.")
        if not self.batch_book or self.batch_book.path != self.batch_path or self.batch_book.changed():
            self.batch_book = excel_io.Workbook(self.batch_path)         # saved again in Excel: read it again
        return excel_io.tasks(self.batch_book.rows(self.batch_sheet.currentText()),
                              *(c.currentData() or 0 for c in self._batch_cols()))

    def _batch_load_tasks(self):
        if self.batch_worker and self.batch_worker.isRunning():
            return
        try:
            tasks = self._read_batch_tasks() if self.batch_path else []
        except Exception as exc:
            tasks = []
            self.log(f"❌ Lỗi đọc Excel: {exc}")
        self._fill_batch_table(tasks)
        self.batch_progress.setValue(0)
        self.batch_retry.setEnabled(False)
        self._apply_row_selection()

    def _fill_batch_table(self, tasks: list[dict]):
        self.batch_tasks = tasks
        self.batch_state = ["pending"] * len(tasks)
        self.batch_detail = [""] * len(tasks)
        self.batch_notes = {}
        self._painted: list = [None] * len(tasks)
        t = self.batch_table
        extra = any("voice_name" in x or "speed_raw" in x for x in tasks)
        t.setUpdatesEnabled(False)
        t.blockSignals(True)
        t.setRowCount(0)                         # new cells go into an empty table: much faster than replacing
        t.setRowCount(len(tasks))
        t.setColumnHidden(B_VOICE, not extra)
        center, bold = Qt.AlignmentFlag.AlignCenter, None
        for i, task in enumerate(tasks):
            task["stt"] = i + 1
            preview = task["text"][:400].replace("\n", " ")
            vals = [str(i + 1), str(task["row_no"]), task["filename"],
                    preview[:160] + ("…" if len(preview) > 160 else ""),
                    f"{len(task['text']):,}".replace(",", "."), "",
                    " • ".join(x for x in (task.get("voice_name") or "(giọng chung)",
                                           f"{task['speed_raw']}×" if task.get("speed_raw") else "") if x) if extra else ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == B_TEXT:
                    it.setToolTip(task["text"][:1500])
                elif c in (B_STT, B_ROW, B_CHARS):
                    it.setTextAlignment(center)
                if c == B_STT:
                    if bold is None:
                        bold = it.font()
                        bold.setBold(True)
                    it.setFont(bold)
                t.setItem(i, c, it)
        t.blockSignals(False)
        t.setUpdatesEnabled(True)
        self._sync_row_buttons()

    def _selection_error(self) -> str:
        try:
            parse_row_selection(self.batch_rows.text(), len(self.batch_tasks))
            return ""
        except ValueError as exc:
            return str(exc)

    def _apply_row_selection(self):
        """Read the STT filter, mark rows that will not run, update the hint and tiles."""
        if self.batch_worker and self.batch_worker.isRunning():
            return
        n = len(self.batch_tasks)
        err = ""
        try:
            chosen = parse_row_selection(self.batch_rows.text(), n) if n else []
        except ValueError as exc:
            err, chosen = str(exc), []
        self.batch_selected = {k - 1 for k in chosen}
        for i in range(n):
            if self.batch_state[i] in ("pending", "unselected"):
                self.batch_state[i] = "pending" if (i in self.batch_selected or err) else "unselected"
        self._paint_all_rows()
        sc = STATUS_COLORS[self.mode]
        if err:
            self.batch_rows_hint.setText("⚠ " + err)
            self.batch_rows_hint.setStyleSheet(f"color:{sc['error']};")
        elif self.batch_rows.text().strip():
            self.batch_rows_hint.setText(f"→ Sẽ chạy {len(chosen)}/{n} dòng.")
            self.batch_rows_hint.setStyleSheet(f"color:{sc['ok']};")
        else:
            self.batch_rows_hint.setText("")
            self.batch_rows_hint.setStyleSheet("")
        self.batch_rows_hint.setVisible(bool(self.batch_rows_hint.text()))
        self._update_tiles()
        if self.batch_path:
            chars = sum(len(self.batch_tasks[i]["text"]) for i in self.batch_selected)
            paid = self._paid_chars()
            msg = f"Sẵn sàng: {len(self.batch_selected)}/{n} dòng • ~{fmt_duration(chars / 14)} audio"
            voice = self._voice_from_combo(self.batch_voice)
            if paid:
                model = (self.batch_model.currentText().strip() if voice and voice.get("provider") == "Inworld"
                         else self._model_for("Inworld")) or MODELS["Inworld"][0]
                cost = usage.cost_of(paid, model, self._usage_data()["plan"])
                money = usage.fmt_usd(cost)
                msg += f" • 💵 {'' if money.startswith('<') else '~'}{money} ({model})"
            self.batch_status.setText(msg + ".")

    def _paid_chars(self) -> int:
        """Characters of the chosen rows that an Inworld voice will read."""
        voice = self._voice_from_combo(self.batch_voice)
        default = (voice or {}).get("provider") == "Inworld"
        if not self.batch_voice_col.currentData():
            return sum(len(self.batch_tasks[i]["text"]) for i in self.batch_selected) if default else 0
        voices, seen, total = self.voice_store.list(), {}, 0
        for i in self.batch_selected:
            name = self.batch_tasks[i].get("voice_name") or ""
            if name not in seen:
                found = excel_io.find_voice(name, voices) if name else None
                seen[name] = (found["provider"] == "Inworld") if found else default
            total += len(self.batch_tasks[i]["text"]) if seen[name] else 0
        return total

    def _paint_all_rows(self):
        self.batch_table.setUpdatesEnabled(False)
        for i, st in enumerate(self.batch_state):
            self._paint_batch_status(i, st, None)
        self.batch_table.setUpdatesEnabled(True)

    def _paint_batch_status(self, i: int, state: str, detail: str | None):
        """detail None = keep the text the row had. Nothing is touched when the cell already looks like that."""
        t = self.batch_table
        if i >= t.rowCount():
            return
        if detail is not None:
            self.batch_detail[i] = detail if state != "pending" else ""
        notes = self.batch_notes.get(i) if state == "ok" else None
        look = (state, self.batch_detail[i], tuple(notes or ()), self.mode)
        if self._painted[i] == look:
            return
        old, self._painted[i] = self._painted[i], look
        colors, detail = STATUS_COLORS[self.mode], self.batch_detail[i]
        it = t.item(i, B_STATUS)
        if notes:
            text, tip = f"⚠ Nghe lại: {'; '.join(notes)}  •  {detail}", "Nên nghe lại:\n• " + "\n• ".join(notes) + f"\n\n{detail}"
        else:
            text, tip = STATUS_TEXT.get(state, state) + (f"  {detail}" if detail else ""), detail
        t.blockSignals(True)
        it.setText(text)
        it.setToolTip(tip)
        it.setForeground(QColor(colors["warn"] if notes else colors.get(state, colors["pending"])))
        f = it.font()
        f.setBold(state in ("ok", "error", "running"))
        it.setFont(f)
        if old is None or (old[0] == "unselected") != (state == "unselected") or old[3] != self.mode:
            # None = the text colour of the stylesheet (the palette's own is black, unreadable on the dark theme)
            t.item(i, B_STT).setData(Qt.ItemDataRole.ForegroundRole,
                                     QColor(colors["pending"]) if state == "unselected" else None)
        t.blockSignals(False)
        t.viewport().update()

    # ---- rows picked in the table
    def _picked_rows(self) -> list[int]:
        return sorted({x.row() for x in self.batch_table.selectionModel().selectedRows()})

    def _sync_row_buttons(self):
        busy = bool(self.batch_worker and self.batch_worker.isRunning()) or self._queue_running()
        picked = bool(self._picked_rows())
        self.batch_again.setEnabled(picked and not busy)
        self.batch_play.setEnabled(picked)
        n = len(self.batch_notes)
        self.batch_pick_notes.setEnabled(n > 0)
        self.batch_pick_notes.setText(f"⚠ Chọn dòng cần nghe lại ({n})" if n else "⚠ Chọn dòng cần nghe lại")

    def select_noted(self):
        t = self.batch_table
        t.blockSignals(True)
        t.clearSelection()
        model = t.selectionModel()
        flags = model.SelectionFlag.Select | model.SelectionFlag.Rows
        for i in sorted(self.batch_notes):
            model.select(t.model().index(i, 0), flags)
        t.blockSignals(False)
        if self.batch_notes:
            t.scrollToItem(t.item(min(self.batch_notes), 0))
        self._sync_row_buttons()

    def _row_file(self, i: int) -> str:
        folder = Path(self.batch_shown_dir or self.batch_output_dir.text().strip())
        name = self.batch_tasks[i]["filename"]
        return next((str(folder / f"{name}{e}") for e in (".mp3", ".mp4") if (folder / f"{name}{e}").is_file()), "")

    def play_selected(self):
        rows = self._picked_rows()
        if rows:
            path = self._row_file(rows[0])
            if path:
                self.open_path(path)
            else:
                self.log(f"⚠ Dòng {rows[0] + 1} chưa có file trong thư mục lưu.")

    def reread_selected(self):
        rows = self._picked_rows()
        if rows and not self._busy_batch():
            self.start_batch(rows=rows)

    def _update_tiles(self):
        st = self.batch_state
        self.tile_total.set(len(st))
        self.tile_ok.set(st.count("ok"))
        self.tile_err.set(st.count("error"))
        self.tile_skip.set(st.count("skipped"))
        sel = self.batch_selected if self.batch_selected or not self.batch_tasks else set()
        chars = sum(len(self.batch_tasks[i]["text"]) for i in sel if i < len(self.batch_tasks))
        self.tile_chars.set(f"{chars:,}".replace(",", "."))
        if len(sel) != len(st):
            self.tile_total.set(f"{len(sel)}/{len(st)}")

    def create_sample_excel(self):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill

        path, _ = QFileDialog.getSaveFileName(self, "Lưu file Excel mẫu",
                                              str(Path(self.batch_output_dir.text() or Path.home()) / "mau_tts.xlsx"),
                                              "Excel (*.xlsx)")
        if not path:
            return
        wb = Workbook()
        ws = wb.active
        ws.title = "TTS"
        ws.append(["filename", "text", "voice", "speed"])
        rows = [
            ("0001", "Xin chào các bạn, [pause 1s] chào mừng đến với kênh của mình.", "", ""),
            ("0002", "Hôm nay chúng ta sẽ cùng tìm hiểu cách tạo giọng đọc tự động từ file Excel.", "", ""),
            ("0003", "Cột voice: ghi tên một giọng trong Thư viện nếu muốn dòng này đọc bằng giọng khác. Cột speed: ví dụ 0.95. "
                     "Để trống cả hai thì dùng giọng và tốc độ chọn trong app.", "", ""),
        ]
        for r in rows:
            ws.append(list(r))
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="10B981")
            c.alignment = Alignment(horizontal="center")
        ws.column_dimensions["A"].width = 14
        ws.column_dimensions["B"].width = 90
        ws.column_dimensions["C"].width = 24
        for row in ws.iter_rows(min_row=2):
            row[0].number_format = "@"
            row[1].alignment = Alignment(wrap_text=True, vertical="top")
        try:
            wb.save(path)
        except PermissionError:
            QMessageBox.critical(self, "Không lưu được", "File đang mở trong Excel. Hãy đóng lại rồi thử lại.")
            return
        self.log(f"📥 Đã tạo file mẫu: {path}")
        self._open_batch_file(path)

    def _resolve_rows(self, indices: list[int], voice: dict, model: str) -> str:
        """Turn the voice / speed columns into settings on each task. Returns what is wrong, '' = fine."""
        voices, unknown, bad = self.voice_store.list(), {}, []
        cache: dict[str, dict | None] = {}
        for i in indices:
            task = self.batch_tasks[i]
            for k in ("voice", "model", "speed", "options"):
                task.pop(k, None)
            name = task.get("voice_name") or ""
            if name:
                if name not in cache:
                    cache[name] = excel_io.find_voice(name, voices)
                own = cache[name]
                if not own:
                    unknown.setdefault(name, []).append(str(task["row_no"]))
                elif own["uid"] != voice["uid"]:
                    prov = own["provider"]
                    task.update(voice=own, model=model if prov == voice["provider"] else self._model_for(prov))
                    task["options"] = self._voice_options(own, "batch", task["model"])
            try:
                speed = excel_io.parse_speed(task.get("speed_raw"))
            except ValueError as exc:
                bad.append(f"dòng {task['row_no']}: {exc}")
                continue
            if speed:
                lo, hi = SPEED_RANGE[(task.get("voice") or voice)["provider"]]
                task["speed"] = max(lo, min(hi, speed))
        lines = [f"• Không có giọng “{n}” trong Thư viện (dòng Excel {', '.join(r[:8])}{'…' if len(r) > 8 else ''})"
                 for n, r in unknown.items()] + [f"• {b}" for b in bad[:8]]
        return "\n".join(lines[:12])

    def _batch_job(self, only_failed: bool = False, only_rows: list[int] | None = None) -> dict | None:
        """Read and check the batch form; a job dict (all the settings of one run) or None after a message.
        only_rows = read exactly these rows of the table again."""
        voice = self._voice_from_combo(self.batch_voice)
        if not voice:
            QMessageBox.warning(self, "Chưa có giọng", "Hãy chọn giọng cho chạy hàng loạt.")
            return None
        if not only_failed and only_rows is None:
            self._batch_load_tasks()
        if not self.batch_tasks:
            QMessageBox.warning(self, "Chưa có dữ liệu", "Hãy chọn file Excel có ít nhất 1 dòng nội dung.")
            return None
        if only_rows is not None:
            indices = [i for i in only_rows if i < len(self.batch_tasks)]
        elif only_failed:
            indices = [i for i, s in enumerate(self.batch_state) if s in ("error", "stopped")]
            if not indices:
                QMessageBox.information(self, "Không có dòng lỗi", "Không có dòng nào cần chạy lại.")
                return None
        else:
            err = self._selection_error()
            if err:
                QMessageBox.warning(self, "Số thứ tự không hợp lệ", err)
                self.batch_rows.setFocus()
                return None
            self._apply_row_selection()
            indices = sorted(self.batch_selected)
            if not indices:
                QMessageBox.warning(self, "Chưa chọn dòng", "Không có dòng nào được chọn để chạy.")
                return None
        out_dir = self.batch_output_dir.text().strip()
        if (only_failed or only_rows is not None) and self.batch_shown_dir:
            out_dir = self.batch_shown_dir           # rows made again belong next to the others
        if not out_dir:
            QMessageBox.warning(self, "Thiếu thư mục", "Hãy chọn thư mục lưu file.")
            return None
        try:
            Path(out_dir).mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            QMessageBox.critical(self, "Thư mục lỗi", f"Không tạo được thư mục:\n{exc}")
            return None
        fmt = self.batch_format.value()
        if fmt in ("mp4", "both") and not find_ffmpeg():
            QMessageBox.critical(self, "Thiếu ffmpeg", "Không tìm thấy ffmpeg nên chưa tạo được MP4. Xem trang 🎬 Video MP4.")
            return None
        prov = voice["provider"]
        if not self._provider_ready(prov):
            return None
        model = self.batch_model.currentText().strip() or MODELS[prov][0]
        speed = self.batch_speed.value()
        problem = self._resolve_rows(indices, voice, model)
        if problem:
            QMessageBox.warning(self, "Cột giọng / tốc độ chưa đúng", problem)
            return None
        for other in dict.fromkeys(self.batch_tasks[i]["voice"]["provider"] for i in indices
                                   if self.batch_tasks[i].get("voice")):
            if not self._provider_ready(other):
                return None
        self.config = self.config_store.save({
            "batch_output_dir": out_dir, "batch_threads": self.batch_threads.value(),
            "batch_skip_existing": self.batch_skip.isChecked(), "batch_merge_all": self.batch_merge.isChecked(),
            f"model_{prov}": model, f"speed_{prov}": speed, "batch_rows": self.batch_rows.text().strip(),
        })
        options = self._voice_options(voice, "batch", model)
        if prov == "Inworld":
            self._save_iw_options("batch")
        again = only_failed or only_rows is not None
        rows = "" if again or len(indices) == len(self.batch_tasks) else self.batch_rows.text().strip()
        return {
            "path": self.batch_path, "sheet": self.batch_sheet.currentText(), "tasks": self.batch_tasks,
            "indices": indices, "rows": rows, "voice": voice, "model": model, "speed": speed, "out_dir": out_dir,
            "fmt": fmt, "video": self._video_settings(), "threads": self.batch_threads.value(),
            "skip": self.batch_skip.isChecked(), "merge": self.batch_merge.isChecked() and not again,
            "merge_name": safe_filename(Path(self.batch_path).stem + "_GOP"), "options": options,
            "retry": again, "force": only_rows is not None,
        }

    def start_batch(self, only_failed: bool = False, rows: list[int] | None = None):
        job = self._batch_job(only_failed, rows)
        if job:
            self._run_batch_job(job)

    def _run_batch_job(self, job: dict):
        """Start a BatchWorker for one job; the table shows that job's rows."""
        if job["tasks"] is not self.batch_tasks:              # a queued job: show its own rows
            self._fill_batch_table(job["tasks"])
            self.batch_selected = set(job["indices"])
            for i in range(len(self.batch_tasks)):
                if i not in self.batch_selected:
                    self.batch_state[i] = "unselected"
        indices = job["indices"]
        self.batch_map = indices
        self.batch_shown_dir = job["out_dir"]
        for i in indices:
            self.batch_state[i] = "pending"
            self.batch_detail[i] = ""
            self.batch_notes.pop(i, None)
        self._paint_all_rows()
        self._update_tiles()
        self.batch_progress.setRange(0, len(indices))
        self.batch_progress.setValue(0)
        self.batch_status.setText(f"Đang chạy 0/{len(indices)}…")
        self.batch_run.setEnabled(False)
        self.batch_retry.setEnabled(False)
        self.batch_stop.setEnabled(True)
        self.batch_run.setText("⏳   Đang chạy…")
        self._sync_queue_buttons()
        voice, prov = job["voice"], job["voice"]["provider"]
        picked = f" (STT {job['rows']})" if job["rows"] else ""
        self.log(f"🚀 Chạy {'lại ' if job['retry'] else ''}{len(indices)} dòng{picked} của {Path(job['path']).name} "
                 f"bằng {voice.get('local_name')} ({prov}, {job['model']}, {job['speed']:.2f}×"
                 f"{self._opts_text(job['options'])}, {job['threads']} luồng, định dạng {job['fmt'].upper()}) "
                 f"→ {job['out_dir']}")
        self.batch_worker = BatchWorker(
            tasks=[job["tasks"][i] for i in indices], voice=voice, model=job["model"], speed=job["speed"],
            out_dir=job["out_dir"], fmt=job["fmt"], video=job["video"], threads=job["threads"],
            skip_existing=job["skip"], merge_all=job["merge"], merge_name=job["merge_name"],
            secrets=self._secrets(), config=self._live_config(), options=job["options"],
            force=job.get("force", False), parent=self,
        )
        self.batch_worker.log.connect(self.log)
        self.batch_worker.usage.connect(self._record_usage)
        self.batch_worker.row_status.connect(self._batch_row_status)
        self.batch_worker.row_note.connect(self._batch_row_note)
        self.batch_worker.progress.connect(self._batch_progress)
        self.batch_worker.finished_summary.connect(self._batch_done)
        self.batch_worker.finished.connect(self._batch_finished)
        self.workers.add(self.batch_worker)
        self.batch_worker.start()
        self._sync_row_buttons()

    def _batch_row_status(self, sub_idx: int, state: str, detail: str):
        if sub_idx >= len(self.batch_map):
            return
        i = self.batch_map[sub_idx]
        self.batch_state[i] = state
        self._paint_batch_status(i, state, detail)
        if state == "running":
            self.batch_table.scrollToItem(self.batch_table.item(i, 0))
        self._update_tiles()

    def _batch_row_note(self, sub_idx: int, notes: list):
        if sub_idx < len(self.batch_map):
            i = self.batch_map[sub_idx]
            self.batch_notes[i] = list(notes)
            self._paint_batch_status(i, self.batch_state[i], None)
            self._sync_row_buttons()

    def _batch_progress(self, done: int, total: int):
        self.batch_progress.setRange(0, max(total, 1))
        self.batch_progress.setValue(done)
        self.batch_status.setText(f"Đang chạy {done}/{total}…")

    def _batch_done(self, s: dict):
        if self._queue_running():                # one file of the queue: no dialog, the queue reports at the end
            job = self.queue_jobs[self.queue_pos]
            job["summary"] = s
            job["status"] = "stopped" if s.get("cancelled") else "done"
            if s.get("fatal"):
                job.update(status="error", message=s["fatal"])
                self.log(f"❌ {Path(job['path']).name}: {s['fatal']}")
            self._refresh_queue(select=self.queue_pos)
            return
        msg = f"Thành công {s.get('ok', 0)} • Lỗi {s.get('error', 0)} • Bỏ qua {s.get('skipped', 0)}"
        if s.get("stopped"):
            msg += f" • Dừng {s['stopped']}"
        if s.get("notes"):
            msg += f" • ⚠ {s['notes']} dòng nên nghe lại"
        head = "⏹ Đã dừng" if s.get("cancelled") else "🎉 Hoàn tất"
        self.batch_status.setText(f"{head}: {msg}")
        self.log(("⏹ " if s.get("cancelled") else "✅ ") + f"Batch xong — {msg}")
        if s.get("merged"):
            self.last_outputs = s["merged"]
        if s.get("fatal"):
            QMessageBox.critical(self, "Batch lỗi", s["fatal"])
        elif not s.get("cancelled"):
            extra = ("\n\n🔗 File gộp:\n" + "\n".join(Path(m).name for m in s["merged"])) if s.get("merged") else ""
            box = QMessageBox(QMessageBox.Icon.Information, "Hoàn tất hàng loạt",
                              f"✅ Thành công: {s.get('ok', 0)}\n❌ Lỗi: {s.get('error', 0)}\n"
                              f"⏭ Bỏ qua: {s.get('skipped', 0)}"
                              + (f"\n⚠ Nên nghe lại: {s['notes']} dòng (bấm “⚠ Chọn dòng cần nghe lại”)" if s.get("notes")
                                 else "") + extra, parent=self)
            open_btn = box.addButton("📂 Mở thư mục", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Đóng", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is open_btn:
                self.open_folder(self.batch_output_dir.text())

    def _batch_finished(self):
        self.workers.discard(self.batch_worker)
        self.batch_run.setEnabled(True)
        self.batch_run.setText("🚀   Chạy hàng loạt")
        self.batch_stop.setEnabled(False)
        self.batch_retry.setEnabled(any(s in ("error", "stopped") for s in self.batch_state))
        if self._queue_running():
            self._queue_next()
        self._sync_queue_buttons()
        self._sync_row_buttons()

    def stop_batch(self):
        if self.batch_worker and self.batch_worker.isRunning():
            self.batch_worker.cancel()
            self._queue_stop = True
            self.batch_stop.setEnabled(False)
            self.batch_status.setText("⏹ Đang dừng — chờ các dòng đang chạy kết thúc…")
            self.log("⏹ Đã yêu cầu dừng batch.")

    # ================================================================ batch queue
    QUEUE_TEXT = {"pending": "⏳ Chờ chạy", "running": "▶ Đang chạy…", "stopped": "⏹ Đã dừng", "error": "❌ Lỗi"}

    def _queue_running(self) -> bool:
        return self.queue_pos is not None

    def _sync_queue_buttons(self):
        if not hasattr(self, "queue_table"):
            return
        busy = bool(self.batch_worker and self.batch_worker.isRunning()) or self._queue_running()
        row = self.queue_table.currentRow() if self.queue_table.selectedItems() else -1
        n = len(self.queue_jobs)
        self.queue_add_btn.setEnabled(not busy)
        self.queue_run_btn.setEnabled(not busy and n > 0)
        self.queue_clear_btn.setEnabled(not busy and n > 0)
        self.queue_del_btn.setEnabled(not busy and row >= 0)
        self.queue_up_btn.setEnabled(not busy and row > 0)
        self.queue_down_btn.setEnabled(not busy and 0 <= row < n - 1)
        self.queue_open_btn.setEnabled(row >= 0)
        self.queue_run_btn.setText(f"▶  Chạy hàng chờ ({n} file)" if n else "▶  Chạy hàng chờ")

    def _queue_status_text(self, job: dict) -> str:
        s = job.get("summary")
        if job["status"] == "done" and s:
            text = f"✅ {s.get('ok', 0)}  ❌ {s.get('error', 0)}  ⏭ {s.get('skipped', 0)}"
            return text + (f"  ⏹ {s['stopped']}" if s.get("stopped") else "") + (f"  ⚠ {s['notes']}" if s.get("notes") else "")
        if job["status"] == "error" and job.get("message"):
            return "❌ " + job["message"]
        return self.QUEUE_TEXT.get(job["status"], job["status"])

    def _refresh_queue(self, select: int | None = None):
        t = self.queue_table
        t.setRowCount(len(self.queue_jobs))
        sc = STATUS_COLORS[self.mode]
        for i, job in enumerate(self.queue_jobs):
            name = Path(job["path"]).name
            vals = [str(i + 1), f"{name} › {job['sheet']}", job["voice"].get("local_name", ""),
                    f"{len(job['indices'])}" + (f" (STT {job['rows']})" if job["rows"] else ""),
                    {"both": "MP3+MP4"}.get(job["fmt"], job["fmt"].upper()), job["out_dir"],
                    self._queue_status_text(job)]
            tips = ["", job["path"], f"{job['voice'].get('provider')} • {job['model']} • {job['speed']:.2f}×",
                    "", "", job["out_dir"], job.get("message", "")]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if tips[c]:
                    it.setToolTip(tips[c])
                if c in (0, 3, 4):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c == 6:
                    st = job["status"]
                    if st == "done":
                        st = "warn" if (job.get("summary") or {}).get("error") else "ok"
                    it.setForeground(QColor(sc.get(st, sc["pending"])))
                    f = it.font()
                    f.setBold(st in ("running", "done", "error"))
                    it.setFont(f)
                t.setItem(i, c, it)
        if select is not None and 0 <= select < len(self.queue_jobs):
            t.selectRow(select)
        self._sync_queue_buttons()

    def queue_add(self):
        if self._busy_batch():
            return
        job = self._batch_job()
        if not job:
            return
        job["status"] = "pending"
        self.queue_jobs.append(job)
        self._refresh_queue(select=len(self.queue_jobs) - 1)
        self.log(f"➕ Hàng chờ #{len(self.queue_jobs)}: {Path(job['path']).name} › {job['sheet']} — "
                 f"{len(job['indices'])} dòng, {job['voice'].get('local_name')}, {job['fmt'].upper()} → {job['out_dir']}")

    def _busy_batch(self) -> bool:
        if (self.batch_worker and self.batch_worker.isRunning()) or self._queue_running():
            QMessageBox.information(self, "Đang chạy", "Hãy chờ lượt chạy hiện tại xong (hoặc bấm ⏹ Dừng).")
            return True
        return False

    def queue_move(self, step: int):
        i = self.queue_table.currentRow()
        j = i + step
        if self._queue_running() or not (0 <= i < len(self.queue_jobs)) or not (0 <= j < len(self.queue_jobs)):
            return
        self.queue_jobs[i], self.queue_jobs[j] = self.queue_jobs[j], self.queue_jobs[i]
        self._refresh_queue(select=j)

    def queue_remove(self):
        i = self.queue_table.currentRow()
        if self._queue_running() or not (0 <= i < len(self.queue_jobs)):
            return
        job = self.queue_jobs.pop(i)
        self._refresh_queue(select=min(i, len(self.queue_jobs) - 1))
        self.log(f"🗑 Đã xoá khỏi hàng chờ: {Path(job['path']).name}")

    def queue_clear(self):
        if self._queue_running() or not self.queue_jobs:
            return
        if QMessageBox.question(self, "Xoá hàng chờ", f"Xoá cả {len(self.queue_jobs)} file khỏi hàng chờ?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.queue_jobs.clear()
        self._refresh_queue()

    def queue_open_folder(self):
        i = self.queue_table.currentRow()
        if 0 <= i < len(self.queue_jobs):
            self.open_folder(self.queue_jobs[i]["out_dir"])

    def run_queue(self):
        if self._busy_batch():
            return
        if not self.queue_jobs:
            QMessageBox.information(self, "Hàng chờ trống", "Hãy bấm ➕ để thêm ít nhất 1 file vào hàng chờ.")
            return
        used = [job["voice"]["provider"] for job in self.queue_jobs]
        used += [job["tasks"][i]["voice"]["provider"] for job in self.queue_jobs for i in job["indices"]
                 if job["tasks"][i].get("voice")]
        for prov in dict.fromkeys(used):
            if not self._provider_ready(prov):
                return
        for job in self.queue_jobs:
            job.update(status="pending", summary=None, message="")
        self._queue_stop = False
        self.queue_pos = 0
        self.log(f"📋 Bắt đầu hàng chờ: {len(self.queue_jobs)} file.")
        self._queue_start(0)

    def _queue_start(self, pos: int):
        self.queue_pos = pos
        job = self.queue_jobs[pos]
        job["status"] = "running"
        self._refresh_queue(select=pos)
        self.log(f"📋 Hàng chờ {pos + 1}/{len(self.queue_jobs)}: {Path(job['path']).name}")
        try:
            Path(job["out_dir"]).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            job.update(status="error", message=f"Không tạo được thư mục: {exc}")
            self.log(f"❌ {job['message']}")
            self._queue_next()
            return
        self._run_batch_job(job)

    def _queue_next(self):
        pos = self.queue_pos
        if not self._queue_stop and pos is not None and pos + 1 < len(self.queue_jobs):
            self._queue_start(pos + 1)
            return
        self._queue_finish()

    def _queue_finish(self):
        self.queue_pos = None
        for job in self.queue_jobs:
            if job["status"] in ("pending", "running"):
                job["status"] = "stopped"
        self._refresh_queue()
        self.batch_retry.setEnabled(False)       # the table holds the last queued file: retry it from the queue instead
        jobs = self.queue_jobs
        ok = sum((j.get("summary") or {}).get("ok", 0) for j in jobs)
        err = sum((j.get("summary") or {}).get("error", 0) for j in jobs)
        skipped = sum((j.get("summary") or {}).get("skipped", 0) for j in jobs)
        done = sum(j["status"] == "done" for j in jobs)
        head = "⏹ Hàng chờ đã dừng" if self._queue_stop else "🎉 Hàng chờ hoàn tất"
        msg = f"{done}/{len(jobs)} file • Thành công {ok} • Lỗi {err} • Bỏ qua {skipped}"
        self.batch_status.setText(f"{head}: {msg}")
        self.log(("⏹ " if self._queue_stop else "✅ ") + f"Hàng chờ xong — {msg}")
        if not self._queue_stop:
            lines = "\n".join(f"{i}. {Path(j['path']).name}: {self._queue_status_text(j)}\n    → {j['out_dir']}"
                              for i, j in enumerate(jobs, 1))
            QMessageBox(QMessageBox.Icon.Information, "Hoàn tất hàng chờ", f"{msg}\n\n{lines}", parent=self).exec()

    # ================================================================ video
    def _pick_video_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh nền", "", "Ảnh (*.jpg *.jpeg *.png *.webp *.bmp)")
        if path:
            self._set_video_image(path)

    def _set_video_image(self, path: str, save: bool = True):
        if path and not Path(path).is_file():
            path = ""
        self.video_image.setText(path)
        self._update_video_preview()
        if save:
            self.config = self.config_store.save({"video_image": path})

    def _video_size_changed(self, key: str):
        if key in VIDEO_SIZES and hasattr(self, "config_store"):
            self.config = self.config_store.save({"video_size": key})
        self._update_video_preview()

    def _pick_video_color(self):
        c = QColorDialog.getColor(QColor(self.video_color), self, "Chọn màu nền")
        if c.isValid():
            self.video_color = c.name()
            self._update_video_color_btn()
            self._update_video_preview()
            self.config = self.config_store.save({"video_color": self.video_color})

    def _update_video_color_btn(self):
        if not hasattr(self, "video_color_btn"):
            return
        pm = QPixmap(18, 18)
        pm.fill(QColor(self.video_color))
        from PyQt6.QtGui import QIcon

        self.video_color_btn.setIcon(QIcon(pm))
        self.video_color_btn.setText(f"  {self.video_color.upper()}   •   Đổi màu")

    def _update_video_preview(self):
        if not hasattr(self, "video_preview"):
            return
        size_key = self.video_size.currentText()
        w, h = VIDEO_SIZES.get(size_key, (1280, 720))
        box_w = max(self.video_preview.width() - 20, 400)
        box_h = max(self.video_preview.height() - 20, 280)
        scale = min(box_w / w, box_h / h)
        pw, ph = int(w * scale), int(h * scale)
        pm = QPixmap(pw, ph)
        pm.fill(QColor(self.video_color))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        img_path = self.video_image.text().strip()
        if img_path:
            src = QPixmap(img_path)
            if not src.isNull():
                s = src.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                painter.drawPixmap((pw - s.width()) // 2, (ph - s.height()) // 2, s)
        else:
            painter.setPen(QColor(255, 255, 255, 170))
            f = QFont(self.font())
            f.setPointSize(max(10, int(ph / 14)))
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(QRectF(0, 0, pw, ph), Qt.AlignmentFlag.AlignCenter, "🎙  Màu nền")
        painter.end()
        self.video_preview.setPixmap(pm)
        self.video_preview_info.setText(f"{w}×{h} px  •  H.264 + AAC  •  "
                                        + ("ảnh: " + Path(img_path).name if img_path else "không dùng ảnh"))

    def make_test_video(self):
        ff = find_ffmpeg()
        if not ff:
            QMessageBox.critical(self, "Thiếu ffmpeg", "Không tìm thấy ffmpeg.")
            return
        outdir = self.tts_output_dir.text().strip() or str(Path.home())
        video = self._video_settings()
        self.video_test_btn.setEnabled(False)
        self.log("🎬 Đang tạo video thử 3 giây…")

        def job(log, cancelled, progress):
            import subprocess
            import tempfile

            with tempfile.TemporaryDirectory() as td:
                a = str(Path(td) / "tone.mp3")
                subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "sine=frequency=440:duration=3", "-c:a", "libmp3lame", a],
                               capture_output=True, check=True,
                               creationflags=0x08000000 if os.name == "nt" else 0)
                Path(outdir).mkdir(parents=True, exist_ok=True)
                out = str(Path(outdir) / "video_thu.mp4")
                make_video(a, out, image_path=video["image"], size=video["size"], bg_color=video["color"])
                return out

        def ok(path):
            self.log(f"✅ Video thử: {path}")
            self.open_path(path)

        self._run(job, ok, lambda e: (self.log("❌ Video thử lỗi: " + e), QMessageBox.critical(self, "Lỗi", e)),
                  finished=lambda: self.video_test_btn.setEnabled(True))

    # ================================================================ window
    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._apply_responsive)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._apply_responsive)
        if not getattr(self, "_shown_once", False):
            self._shown_once = True
            if self.height() < 700:  # small / high-DPI laptop screens: give pages the room
                QTimer.singleShot(0, self._toggle_log)

    def _apply_responsive(self):
        if not hasattr(self, "stack"):
            return
        avail = self.stack.width() - 24
        for r in self.responsive:
            r.update_for(avail)
        room = self.chip_box.width() - 10
        for c in (self.chip_usage, self.chip_ffmpeg, self.chip_omni, self.chip_inworld, self.chip_voices):
            if c is self.chip_usage and not getattr(self, "_usage_chip_on", False):
                c.hide()
                continue
            need = c.sizeHint().width() + 8
            c.setVisible(room >= need)
            if room >= need:
                room -= need
        if self.stack.currentIndex() == PAGE_VIDEO:
            self._update_video_preview()

    def _restore_geometry(self):
        geo = self.config.get("window_geometry")
        if geo:
            try:
                if self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii"))):
                    return
            except Exception:
                pass
        scr = QGuiApplication.primaryScreen().availableGeometry()
        w, h = min(1400, scr.width() - 40), min(900, scr.height() - 60)
        self.resize(w, h)
        self.move(scr.x() + (scr.width() - w) // 2, scr.y() + (scr.height() - h) // 2)

    def closeEvent(self, e):
        running = [w for w in list(self.workers) if w.isRunning()]
        if any(not getattr(w, "quiet", False) for w in running) and not self._quitting_for_update:
            if QMessageBox.question(self, "Đang xử lý",
                                    "Vẫn còn tác vụ đang chạy. Dừng lại và thoát?") != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self._queue_stop = True              # do not start the next queued file while closing
            for w in running:
                w.cancel()
            for w in running:
                w.wait(8000)
        omni.ENGINE.stop()
        self._flush_log()
        if self._log_file:
            self._log_file.close()
            self._log_file = None
        try:
            self.config_store.save({"window_geometry": bytes(self.saveGeometry().toBase64()).decode("ascii")})
        except Exception:
            pass
        e.accept()


def _install_excepthook():
    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"\n==== {datetime.now():%Y-%m-%d %H:%M:%S} UNCAUGHT ====\n{text}\n")
        except Exception:
            pass
        if os.getenv("TTS_SELFCHECK"):
            sys.__excepthook__(exc_type, exc, tb)
            return
        try:
            QMessageBox.critical(None, "Lỗi không mong muốn",
                                 f"{exc}\n\nChi tiết đã ghi vào:\n{LOG_PATH}")
        except Exception:
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def main():
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TTSCloneStudio.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("TTSCloneStudio")
    app.setStyle("Fusion")
    from PyQt6.QtGui import QIcon

    app.setWindowIcon(QIcon(resource_path("assets/app.ico" if os.name == "nt" else "assets/app.png")))
    _install_excepthook()
    w = MainWindow()
    w.show()
    if os.getenv("TTS_SELFCHECK"):  # automated check of a built app (CI)
        import selfcheck

        QTimer.singleShot(1500, lambda: selfcheck.run(w, app))
        QTimer.singleShot(240000, app.quit)  # hard stop
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
