from dataclasses import asdict
from pathlib import Path
import json
import time
import numpy as np
from PySide6.QtCore import Qt, QSettings, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QDoubleSpinBox,
    QSpinBox,
    QCheckBox,
    QFileDialog,
    QMessageBox,
    QStackedWidget,
    QListWidget,
    QSplitter,
    QFrame,
    QGroupBox,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QDialog,
    QTextBrowser,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QSlider,
    QPlainTextEdit,
)
from . import __version__
from .cameras import discover
from .imaging import normalized, read_image, write_image
from .processing import (StackOptions, stack_source, finish_image, export_prepared, create_master,
                         Cancelled, input_frame_range)
from .sources import open_source
from .widgets import ImageView, Histogram, QualityPlot
from .workers import TaskWorker, CameraWorker
from .controls import CameraModeSelector, SliderControl
from .theme import ThemeController
from .preview import preview_frame, preview_sample

ICON_PATH = Path(__file__).resolve().parent / "assets/planetary-studio.png"


def button(text, callback=None, primary=False):
    b = QPushButton(text)
    b.setProperty("primary", primary)
    if callback:
        b.clicked.connect(callback)
    return b


def group(title):
    box = QGroupBox(title)
    box.setLayout(QVBoxLayout())
    return box


def number(lo, hi, value, decimals=2, suffix=""):
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setDecimals(decimals)
    spin.setValue(value)
    spin.setSuffix(suffix)
    return spin


def integer(lo, hi, value):
    spin = QSpinBox()
    spin.setRange(lo, hi)
    spin.setValue(value)
    return spin


def page_layout(title, subtitle):
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(22, 18, 22, 18)
    heading = QLabel(title)
    heading.setObjectName("pageTitle")
    layout.addWidget(heading)
    hint = QLabel(subtitle)
    hint.setWordWrap(True)
    hint.setProperty("secondary", True)
    hint.setStyleSheet("padding-bottom: 8px;")
    layout.addWidget(hint)
    rule = QFrame()
    rule.setFrameShape(QFrame.HLine)
    rule.setFrameShadow(QFrame.Plain)
    layout.addWidget(rule)
    return page, layout


def scroll_panel(widget):
    panel = QScrollArea()
    panel.setWidgetResizable(True)
    panel.setWidget(widget)
    panel.setMinimumWidth(400)
    panel.setMaximumWidth(460)
    return panel


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Planetary Studio")
        self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.resize(1240, 830)
        self.setMinimumSize(1000, 640)
        self.settings = QSettings("PlanetaryStudio", "PlanetaryStudio")
        from .diagnostics import DiagnosticLog
        self.diagnostic_log = DiagnosticLog(self.settings)
        self.camera_settings = json.loads(self.settings.value("camera_settings", "{}"))
        self.camera_worker, self.job, self.scan_worker = None, None, None
        self.capture_streaming, self.capture_pending, self.capture_has_frame = False, False, False
        self.devices, self.source_path, self.result = [], None, None
        self.original, self.finished_image, self.last_capture_image = None, None, None
        self.sharpen_sample_indices = None
        self.last_recording = ""
        self.finish_generation = 0
        self.preview_generation = 0
        self.preparation_generation = 0
        self.manual_alignment_points = None
        self.last_frame_preview = None
        self.preview_worker, self.sample_result = None, None
        self.source_info = {}
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(200)
        self.preview_timer.timeout.connect(self.update_frame_preview)
        self.batch_paths = []
        self.batch_directory = self.settings.value("batch_output_directory", str(Path.home() / "Pictures/Planetary Studio"))
        self._project_path = None
        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("workspaceNavigation")
        for text in ("Capture", "Prepare & Stack", "Sharpen", "Batch Queue", "Camera Support"):
            self.nav.addItem(text)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.build_capture())
        self.pages.addWidget(self.build_stack())
        self.pages.addWidget(self.build_sharpen())
        self.pages.addWidget(self.build_batch())
        self.pages.addWidget(self.build_support())
        sidebar = QWidget()
        sidebar.setObjectName("navigation")
        sidebar.setFixedWidth(196)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(14, 18, 14, 14)
        side_layout.setSpacing(10)
        brand = QHBoxLayout()
        brand_icon = QLabel()
        brand_icon.setPixmap(QIcon(str(ICON_PATH)).pixmap(36, 36))
        brand.addWidget(brand_icon)
        brand_name = QLabel("Planetary\nStudio")
        brand_name.setObjectName("brandName")
        brand.addWidget(brand_name, 1)
        side_layout.addLayout(brand)
        side_layout.addWidget(self.nav, 1)
        side_layout.addWidget(QLabel("Appearance"))
        self.appearance_combo = QComboBox()
        self.appearance_combo.setObjectName("appearanceMode")
        self.appearance_combo.setAccessibleName("Appearance")
        for title, value in (("Follow system", "system"), ("Light", "light"), ("Dark", "dark")):
            self.appearance_combo.addItem(title, value)
        side_layout.addWidget(self.appearance_combo)
        layout.addWidget(sidebar)
        layout.addWidget(self.pages, 1)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        self.setCentralWidget(central)
        self.theme = ThemeController(self, self.settings)
        self.appearance_combo.setCurrentIndex(self.appearance_combo.findData(self.theme.mode))
        self.appearance_combo.currentIndexChanged.connect(
            lambda: self.theme.set_mode(self.appearance_combo.currentData())
        )
        self.statusBar().showMessage(f"Planetary Studio {__version__} · Capture → Prepare → Stack → Sharpen")
        menu = self.menuBar().addMenu("File")
        for text, callback, shortcut in [
            ("Open recording or images…", self.pick_source, "Ctrl+O"),
            ("Open project…", self.load_project, "Ctrl+Shift+O"),
            ("Save project…", self.save_project, "Ctrl+S"),
            ("Export finished image…", self.save_finished, "Ctrl+E"),
            ("Camera settings…", self.configure_cameras, ""),
            ("Quit", self.close, "Ctrl+Q"),
        ]:
            action = QAction(text, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(callback)
            menu.addAction(action)
        help_menu = self.menuBar().addMenu("Help")
        about = QAction("Getting started", self)
        about.triggered.connect(lambda: self.nav.setCurrentRow(4))
        help_menu.addAction(about)
        view_menu = self.menuBar().addMenu("View")
        theme_menu = view_menu.addMenu("Appearance")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self.theme_actions = {}
        for title, value in (("Follow system", "system"), ("Light", "light"), ("Dark", "dark")):
            action = QAction(title, self)
            action.setCheckable(True)
            action.setChecked(self.theme.mode == value)
            action.triggered.connect(lambda checked, mode=value: self.theme.set_mode(mode))
            theme_group.addAction(action)
            theme_menu.addAction(action)
            self.theme_actions[value] = action
        self.theme.changed.connect(self.appearance_changed)
        self.sharpen_timer = QTimer(self)
        self.sharpen_timer.setSingleShot(True)
        self.sharpen_timer.setInterval(250)
        self.sharpen_timer.timeout.connect(self.update_sharpen)
        self.sharpen_worker = None
        self.log(f"Planetary Studio {__version__} started")

    def appearance_changed(self, mode):
        with QSignalBlocker(self.appearance_combo):
            self.appearance_combo.setCurrentIndex(self.appearance_combo.findData(mode))
        for value, action in self.theme_actions.items():
            action.setChecked(value == mode)

    def error(self, message):
        self.log(message)
        QMessageBox.warning(self, "Planetary Studio", message)

    def log(self, message):
        self.statusBar().showMessage(message, 20000)
        line = self.diagnostic_log.append(message)
        if hasattr(self, "diagnostics"):
            self.diagnostics.appendPlainText(line)

    def build_capture(self):
        page, layout = page_layout(
            "Capture",
            "Connect a camera, choose a sensor mode, and record raw frames. Scroll to zoom; double-click the image to fit.",
        )
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        self.capture_view = ImageView("Choose a camera or use the simulator")
        self.capture_histogram = Histogram()
        self.capture_stats = QLabel("No camera connected")
        ll.addWidget(self.capture_view, 1)
        ll.addWidget(self.capture_histogram)
        ll.addWidget(self.capture_stats)
        panel = QWidget()
        pl = QVBoxLayout(panel)
        camera = group("Camera")
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(260)
        camera.layout().addWidget(self.device_combo)
        row = QHBoxLayout()
        self.scan_button = button("Scan cameras", self.scan_cameras)
        row.addWidget(self.scan_button)
        row.addWidget(button("Settings…", self.configure_cameras))
        camera.layout().addLayout(row)
        self.connect_button = button("Connect", self.connect_camera, True)
        camera.layout().addWidget(self.connect_button)
        self.mode_selector = CameraModeSelector()
        camera.layout().addWidget(self.mode_selector)
        self.preview_button = button("Start live view", self.start_preview, True)
        self.preview_button.setEnabled(False)
        camera.layout().addWidget(self.preview_button)
        pl.addWidget(camera)
        self.controls_box = group("Sensor controls")
        self.controls_form = QFormLayout()
        self.controls_box.layout().addLayout(self.controls_form)
        pl.addWidget(self.controls_box)
        recording = group("Recording")
        form = QFormLayout()
        self.record_duration = number(0, 3600, 60, 0, " seconds")
        self.record_duration.setToolTip("0 records until you press Stop recording.")
        form.addRow("Time limit", self.record_duration)
        recording.layout().addLayout(form)
        self.record_button = button("Record SER…", self.record, True)
        self.record_button.setEnabled(False)
        recording.layout().addWidget(self.record_button)
        self.use_recording_button = button("Send last recording to Stack", self.use_recording)
        self.use_recording_button.setEnabled(False)
        recording.layout().addWidget(self.use_recording_button)
        self.snapshot_button = button("Save snapshot…", self.snapshot)
        self.snapshot_button.setEnabled(False)
        recording.layout().addWidget(self.snapshot_button)
        note = QLabel(
            "SER preserves raw Bayer, monochrome, or RGB pixels at 8 or 16 bits. Preview color conversion does not alter raw recordings."
        )
        note.setWordWrap(True)
        note.setProperty("secondary", True)
        recording.layout().addWidget(note)
        pl.addWidget(recording)
        pl.addStretch()
        split.addWidget(left)
        split.addWidget(scroll_panel(panel))
        split.setStretchFactor(0, 1)
        layout.addWidget(split, 1)
        # The simulator is available without scanning physical cameras at launch.
        from .cameras.simulator import discover as simulated_devices

        self.devices = simulated_devices()
        for d in self.devices:
            self.device_combo.addItem(d.name, d)
        return page

    def scan_cameras(self):
        if self.camera_worker and self.camera_worker.isRunning():
            self.error("Disconnect the camera before scanning or changing driver settings.")
            return
        if self.scan_worker and self.scan_worker.isRunning():
            return
        self.scan_button.setEnabled(False)
        self.log("Scanning camera connections…")
        self.scan_worker = TaskWorker(
            lambda progress, cancel: discover(self.camera_settings, include_system=False)
        )
        self.scan_worker.succeeded.connect(self.cameras_found)
        self.scan_worker.failed.connect(self.error)
        self.scan_worker.finished.connect(lambda: self.scan_button.setEnabled(True))
        self.scan_worker.start()

    def cameras_found(self, result):
        devices, messages = result
        from .cameras.system import discover as system_discover

        try:
            devices += system_discover()
        except Exception as e:
            messages.append(str(e))
        self.devices = devices
        self.device_combo.clear()
        for d in devices:
            self.device_combo.addItem(f"{d.name} [{d.backend}]", d)
        preferred = next((i for i, d in enumerate(devices) if "NexImage" in d.name and d.backend == "UVC"), 0)
        self.device_combo.setCurrentIndex(preferred)
        for message in messages:
            self.log(message)
        self.log(f"{len(devices)} camera connections available")

    def connect_camera(self):
        if self.camera_worker and self.camera_worker.isRunning():
            self.camera_worker.stop_event.set()
            self.connect_button.setEnabled(False)
            self.log("Closing camera and finalizing any recording…")
            return
        device = self.device_combo.currentData()
        if not device:
            return
        self.connect_button.setEnabled(False)
        self.device_combo.setEnabled(False)
        self.scan_button.setEnabled(False)
        self.camera_worker = CameraWorker(device)
        self.camera_worker.ready.connect(self.camera_ready)
        self.camera_worker.preview.connect(self.camera_preview)
        self.camera_worker.capture_state.connect(self.camera_state_changed)
        self.camera_worker.status.connect(self.log)
        self.camera_worker.failed.connect(self.error)
        self.camera_worker.recorded.connect(self.recording_saved)
        self.camera_worker.finished.connect(self.camera_closed)
        self.camera_worker.start()

    def camera_ready(self, modes, controls):
        self.capture_streaming, self.capture_pending, self.capture_has_frame = False, False, False
        self.mode_selector.set_modes(modes)
        self.preview_button.setText("Start live view")
        self.preview_button.setEnabled(True)
        self.connect_button.setText("Disconnect")
        self.connect_button.setEnabled(True)
        while self.controls_form.rowCount():
            self.controls_form.removeRow(0)
        for name, (lo, hi, current) in controls.items():
            control = SliderControl(lo, hi, current, name)
            control.valueChanged.connect(
                lambda value, n=name: (
                    self.camera_worker.command("control", n, value)
                    if self.camera_worker and self.camera_worker.isRunning()
                    else None
                )
            )
            self.controls_form.addRow(name, control)
        self.log("Camera connected. Choose capture settings, then start live view. Stop live view to change settings.")

    def start_preview(self):
        mode = self.mode_selector.selected_mode()
        if self.camera_worker and mode:
            self.capture_pending = True
            if self.capture_streaming:
                self.camera_worker.command("stop")
            else:
                self.camera_worker.command("start", mode)
            self.preview_button.setEnabled(False)
            self.record_button.setEnabled(False)
            self.mode_selector.setEnabled(False)
            if not self.capture_streaming:
                self.capture_has_frame = False

    def camera_state_changed(self, streaming, recording):
        self.capture_streaming, self.capture_pending = streaming, False
        if not streaming:
            self.capture_has_frame = False
        self.preview_button.setText("Stop live view" if streaming else "Start live view")
        self.preview_button.setToolTip(
            "Stopping live view also finishes the current recording. The camera stays connected."
            if streaming else "Start acquisition with the selected resolution, color and bit depth."
        )
        self.preview_button.setEnabled(True)
        self.mode_selector.setEnabled(not streaming)
        self.record_button.setProperty("recording", recording)
        self.record_button.setText("Stop recording" if recording else "Record SER…")
        self.record_button.setEnabled(streaming and self.capture_has_frame)
        if not streaming:
            self.capture_stats.setText("Live view stopped · camera connected")

    def camera_preview(self, image, stats):
        if not self.capture_streaming or self.capture_pending:
            return
        self.capture_has_frame = True
        self.last_capture_image = image
        self.capture_view.set_image(image)
        self.capture_histogram.set_image(image)
        self.capture_stats.setText(
            f"{stats['shape'][1]} × {stats['shape'][0]} · {stats['bits']}-bit {stats['pattern']} · "
            f"{stats['fps']:.1f} fps · {stats['recorded']:,} recorded · {stats['dropped']:,} dropped"
            + (f" · {stats['invalid']:,} damaged frames skipped" if stats.get("invalid") else "")
        )
        self.record_button.setEnabled(True)
        self.snapshot_button.setEnabled(True)
        self.record_button.setText("Stop recording" if stats["recording"] else "Record SER…")
        self.record_button.setProperty("recording", stats["recording"])

    def camera_closed(self):
        self.capture_streaming, self.capture_pending, self.capture_has_frame = False, False, False
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Connect")
        self.device_combo.setEnabled(True)
        self.scan_button.setEnabled(True)
        self.preview_button.setEnabled(False)
        self.preview_button.setText("Start live view")
        self.mode_selector.setEnabled(False)
        self.record_button.setEnabled(False)
        self.record_button.setProperty("recording", False)
        self.record_button.setText("Record SER…")
        self.capture_stats.setText("No camera connected")
        self.log("Camera disconnected")

    def record(self):
        if self.record_button.property("recording"):
            self.camera_worker.command("stop_record")
            self.record_button.setEnabled(False)
            return
        path = self.save_file(
            "Record raw camera frames", "planet-" + time.strftime("%Y%m%d-%H%M%S") + ".ser",
            "SER recording (*.ser)", ".ser",
        )
        if not path:
            return
        self.camera_worker.command("record", path, self.record_duration.value(), True)
        self.record_button.setEnabled(False)

    def recording_saved(self, path, frames):
        self.last_recording = path
        self.use_recording_button.setEnabled(frames > 0)
        self.record_button.setProperty("recording", False)
        self.record_button.setText("Record SER…")
        self.record_button.setEnabled(self.capture_streaming and self.capture_has_frame and not self.capture_pending)

    def use_recording(self):
        if self.last_recording:
            self.set_source(self.last_recording)
            self.nav.setCurrentRow(1)

    def snapshot(self):
        if self.last_capture_image is not None:
            self.export_dialog(self.last_capture_image, "snapshot")

    def build_stack(self):
        page, layout = page_layout(
            "Prepare & Stack",
            "Prepare frames, set alignment points, and stack the selected frames.",
        )
        row = QHBoxLayout()
        row.addWidget(button("Open recording / images…", self.pick_source, True))
        row.addWidget(button("Open image folder…", self.pick_folder))
        self.source_label = QLabel("No input selected")
        self.source_label.setWordWrap(True)
        row.addWidget(self.source_label, 1)
        layout.addLayout(row)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("View"))
        self.frame_view_mode = QComboBox()
        self.frame_view_mode.addItems(["Original frame", "Prepared frame", "Sample stack", "Full stack"])
        self.frame_view_mode.setAccessibleName("Preview view")
        self.frame_view_mode.setCurrentIndex(1)
        self.frame_view_mode.model().item(2).setEnabled(False)
        self.frame_view_mode.model().item(3).setEnabled(False)
        toolbar.addWidget(self.frame_view_mode)
        self.preview_brighten = QCheckBox("Brighten preview")
        self.preview_brighten.setToolTip("Display only. This does not change the exported image.")
        toolbar.addWidget(self.preview_brighten)
        toolbar.addStretch()
        toolbar.addWidget(QLabel("Sample frames"))
        self.sample_count = integer(2, 64, 12)
        self.sample_button = button("Preview sample", self.run_sample)
        self.sample_button.setToolTip("Stack a few frames spread across the recording, using the current settings.")
        self.sample_button.setEnabled(False)
        toolbar.addWidget(self.sample_count)
        toolbar.addWidget(self.sample_button)
        layout.addLayout(toolbar)
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        self.stack_view = ImageView("Open a SER, video, or image sequence")
        self.stack_view.markerClicked.connect(self.edit_alignment_point)
        self.frame_slider = QSlider(Qt.Horizontal)
        self.frame_slider.setEnabled(False)
        self.frame_slider.setAccessibleName("Preview frame")
        self.frame_slider.valueChanged.connect(self.inspect_frame)
        self.preview_details = QLabel("Open a recording to preview settings on one frame or a short sample.")
        self.preview_details.setWordWrap(True)
        self.preview_details.setProperty("secondary", True)
        self.quality_plot = QualityPlot()
        ll.addWidget(self.stack_view, 1)
        ll.addWidget(self.frame_slider)
        ll.addWidget(self.preview_details)
        quality_row = QHBoxLayout()
        quality_row.addWidget(QLabel("Quality graph"))
        self.quality_order = QComboBox()
        self.quality_order.addItems(["Best to worst", "Recording order"])
        self.quality_order.currentIndexChanged.connect(
            lambda i: self.quality_plot.set_order("ranked" if i == 0 else "recording"))
        quality_row.addWidget(self.quality_order)
        quality_row.addStretch()
        ll.addLayout(quality_row)
        ll.addWidget(self.quality_plot)
        panel = QWidget()
        pl = QVBoxLayout(panel)
        prep = group("Preparation")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.target_combo = QComboBox()
        self.target_combo.addItems(["Planet", "Moon / Sun"])
        self.target_combo.setToolTip("Planet centers the detected object. Moon / Sun keeps surface framing and disables object rejection.")
        form.addRow("Target", self.target_combo)
        self.bayer_combo = QComboBox()
        self.bayer_combo.addItems(["AUTO", "MONO", "RGGB", "GRBG", "GBRG", "BGGR"])
        self.bayer_combo.setToolTip(
            "AUTO uses the SER header. Raw grayscale AVI files and images may need a Bayer pattern. Preview the colors before stacking."
        )
        form.addRow("Bayer pattern", self.bayer_combo)
        self.crop_w, self.crop_h = integer(0, 20000, 0), integer(0, 20000, 0)
        self.crop_w.setSpecialValueText("Full width")
        self.crop_h.setSpecialValueText("Full height")
        form.addRow("Crop width", self.crop_w)
        form.addRow("Crop height", self.crop_h)
        self.first_frame, self.last_frame = integer(1, 2_000_000_000, 1), integer(0, 2_000_000_000, 0)
        self.last_frame.setSpecialValueText("Last frame")
        self.first_frame.setToolTip("First included frame, numbered from 1. Applies to sample previews, stacking, and prepared SER export.")
        self.last_frame.setToolTip("Last included frame. Zero uses the end of the recording.")
        form.addRow("First frame", self.first_frame)
        form.addRow("Last frame", self.last_frame)
        self.dark_path, self.flat_path = QLineEdit(), QLineEdit()
        for title, field in [("Dark master", self.dark_path), ("Flat master", self.flat_path)]:
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(button("…", lambda checked=False, f=field: self.pick_calibration(f)))
            form.addRow(title, row)
        prep.layout().addLayout(form)
        self.hot_pixels = QCheckBox("Remove hot pixels")
        self.hot_pixels.setToolTip("Remove isolated bright sensor pixels while preserving the Bayer color pattern.")
        self.brightness = QCheckBox("Normalize brightness")
        self.brightness.setToolTip("Match the mean brightness of stacked frames to the reference image.")
        prep.layout().addWidget(self.hot_pixels)
        prep.layout().addWidget(self.brightness)
        prep.layout().addWidget(button("Export prepared SER…", self.prepare_export))
        prep.layout().addWidget(button("Calibration master…", self.master_export))
        pl.addWidget(prep)
        detection = group("Object detection")
        self.reject_missing = QCheckBox("Reject missing object")
        self.reject_missing.setToolTip("Exclude frames where no object meets the detection threshold and minimum size. Applies in Planet mode.")
        self.reject_cutoff = QCheckBox("Reject cut-off object")
        self.reject_cutoff.setToolTip("Reject objects touching the recording boundary or clipped by the chosen crop. Frames with no detected object are also rejected.")
        self.show_object = QCheckBox("Show detected object")
        self.show_object.setToolTip("The dashed amber box shows detection in Prepared frame view. Check the box and rejection message before processing.")
        detection.layout().addWidget(self.reject_missing)
        detection.layout().addWidget(self.reject_cutoff)
        detection.layout().addWidget(self.show_object)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.object_threshold = SliderControl(0, 100, 0, "Object detection threshold")
        self.object_threshold.spin.setDecimals(1)
        self.object_threshold.spin.setSingleStep(0.1)
        self.object_threshold.spin.setSuffix(" %")
        self.object_threshold.spin.setSpecialValueText("Auto")
        self.object_threshold.setToolTip("Auto estimates the background and noise in each frame. A manual value uses a fixed percentage of full brightness, before preview brightening or normalization.")
        self.min_object_size = integer(2, 20000, 15)
        self.min_object_size.setSuffix(" px")
        self.min_object_size.setToolTip("The detected object must be at least this wide and high. Lower this for a small planet; raise it to ignore noise and small bright spots.")
        form.addRow("Detection threshold", self.object_threshold)
        form.addRow("Minimum object size", self.min_object_size)
        detection.layout().addLayout(form)
        detection_note = QLabel("Keep best applies after rejected frames are removed. Object rejection is disabled in Moon / Sun mode.")
        detection_note.setWordWrap(True)
        detection.layout().addWidget(detection_note)
        pl.addWidget(detection)
        stack = group("Selection & alignment")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.keep_percent = number(0.1, 100, 25, 1, "%")
        self.keep_percent.valueChanged.connect(self.quality_plot.set_keep_percent)
        form.addRow("Keep best", self.keep_percent)
        self.quality_method = QComboBox()
        for label, value in (("Gradient", "gradient"), ("Laplacian", "laplacian"),
                             ("Brenner", "brenner"), ("Brightness", "brightness")):
            self.quality_method.addItem(label, value)
        self.quality_method.setToolTip("Gradient is the default. Laplacian is more sensitive to fine detail and noise. Brenner measures contrast across two pixels. Brightness ranks clearer, brighter frames; it does not measure sharpness.")
        self.quality_noise = number(0, 3, 0.7, 1, " px")
        self.quality_noise.setSingleStep(0.1)
        self.quality_noise.setToolTip("Gaussian smoothing before quality estimation. Increase it when sensor noise is being ranked as detail. This does not blur the output. Brightness ignores this setting.")
        form.addRow("Quality estimator", self.quality_method)
        form.addRow("Noise smoothing", self.quality_noise)
        self.local_alignment = QCheckBox("Local alignment points")
        self.local_alignment.setChecked(True)
        form.addRow(self.local_alignment)
        self.quality_mode = QComboBox()
        self.quality_mode.addItems(["Local", "Global"])
        self.quality_mode.setToolTip(
            "Local ranks frames separately for each point. Global uses the same best frames everywhere and can help avoid patch seams."
        )
        form.addRow("Frame ranking", self.quality_mode)
        self.show_alignment = QCheckBox("Show alignment points")
        self.show_alignment.setToolTip("Overlay the alignment boxes in Prepared frame, Sample stack, and Full stack views.")
        form.addRow(self.show_alignment)
        self.ap_size = integer(16, 512, 64)
        self.ap_size.setSingleStep(16)
        form.addRow("Point size", self.ap_size)
        self.ap_min_brightness = SliderControl(0, 100, 10, "Minimum alignment brightness")
        self.ap_min_brightness.spin.setDecimals(1)
        self.ap_min_brightness.spin.setSingleStep(0.1)
        self.ap_min_brightness.spin.setSuffix(" %")
        self.ap_min_brightness.setToolTip(
            "Minimum brightness at the center of an automatic alignment point, as a percentage of full scale. Lower it for dim targets. Brighten preview does not change this threshold."
        )
        form.addRow("Minimum brightness", self.ap_min_brightness)
        self.edit_points = QCheckBox("Edit alignment points")
        self.edit_points.setToolTip("In Prepared frame view: click to add a point, right-click to remove the nearest point.")
        form.addRow(self.edit_points)
        point_buttons = QHBoxLayout()
        point_buttons.addWidget(button("Auto grid", self.regenerate_alignment_points))
        point_buttons.addWidget(button("Clear", self.clear_alignment_points))
        form.addRow(point_buttons)
        self.alignment_status = QLabel("Automatic grid. Enable editing to add or remove points.")
        self.alignment_status.setWordWrap(True)
        form.addRow(self.alignment_status)
        self.scale_combo = QComboBox()
        self.scale_combo.addItems(["Native size", "1.5× resample", "2× resample"])
        self.scale_combo.setToolTip("Lanczos enlargement; this is not drizzle reconstruction.")
        form.addRow("Output size", self.scale_combo)
        stack.layout().addLayout(form)
        self.stack_button = button("Stack recording", self.run_stack, True)
        self.stack_button.setEnabled(False)
        self.save_stack_button = button("Export stack…", self.save_stack)
        self.save_stack_button.setEnabled(False)
        self.to_sharpen_button = button("Open in Sharpen", self.continue_to_sharpen)
        self.to_sharpen_button.setEnabled(False)
        pl.addWidget(stack)
        pl.addStretch()
        split.addWidget(left)
        split.addWidget(scroll_panel(panel))
        split.setStretchFactor(0, 1)
        layout.addWidget(split, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        row = QHBoxLayout()
        row.addWidget(self.progress, 1)
        self.cancel_button = button("Cancel", self.cancel_processing)
        self.cancel_button.setEnabled(False)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        actions = QHBoxLayout()
        actions.addWidget(self.stack_button, 1)
        actions.addWidget(self.save_stack_button)
        actions.addWidget(self.to_sharpen_button)
        layout.addLayout(actions)
        self.frame_view_mode.currentIndexChanged.connect(self.view_changed)
        self.preview_brighten.toggled.connect(self.view_changed)
        self.show_alignment.toggled.connect(self.view_changed)
        self.edit_points.toggled.connect(self.alignment_editing_changed)
        self.ap_min_brightness.valueChanged.connect(self.preparation_changed)
        self.quality_mode.currentIndexChanged.connect(self.preparation_changed)
        self.quality_method.currentIndexChanged.connect(self.preparation_changed)
        self.quality_method.currentIndexChanged.connect(
            lambda: self.quality_noise.setEnabled(self.quality_method.currentData() != "brightness"))
        self.show_object.toggled.connect(self.view_changed)
        self.object_threshold.valueChanged.connect(self.preparation_changed)
        self.target_combo.currentIndexChanged.connect(
            lambda i: detection.setEnabled(i == 0))
        self.local_alignment.toggled.connect(self.quality_mode.setEnabled)
        for combo in (self.target_combo, self.bayer_combo, self.scale_combo):
            combo.currentIndexChanged.connect(self.preparation_changed)
        for spin in (self.crop_w, self.crop_h, self.keep_percent, self.ap_size, self.first_frame, self.last_frame,
                     self.min_object_size, self.quality_noise):
            spin.valueChanged.connect(self.preparation_changed)
        for check in (self.hot_pixels, self.brightness, self.local_alignment, self.reject_missing, self.reject_cutoff):
            check.toggled.connect(self.preparation_changed)
        for field in (self.dark_path, self.flat_path):
            field.editingFinished.connect(self.preparation_changed)
        return page

    def options(self):
        return StackOptions(
            keep_percent=self.keep_percent.value(),
            bayer=self.bayer_combo.currentText(),
            center_object=self.target_combo.currentIndex() == 0,
            crop_width=self.crop_w.value(),
            crop_height=self.crop_h.value(),
            dark_path=self.dark_path.text(),
            flat_path=self.flat_path.text(),
            remove_hot_pixels=self.hot_pixels.isChecked(),
            local_alignment=self.local_alignment.isChecked(),
            alignment_size=self.ap_size.value(),
            scale=(1.0, 1.5, 2.0)[self.scale_combo.currentIndex()],
            normalize_brightness=self.brightness.isChecked(),
            alignment_min_brightness=self.ap_min_brightness.spin.value() / 100,
            manual_alignment_points=(list(self.manual_alignment_points)
                                     if self.manual_alignment_points is not None else None),
            local_quality=self.quality_mode.currentIndex() == 0,
            first_frame=self.first_frame.value(),
            last_frame=self.last_frame.value(),
            quality_method=self.quality_method.currentData(),
            quality_noise_sigma=self.quality_noise.value(),
            reject_missing_object=self.reject_missing.isChecked(),
            reject_cutoff_object=self.reject_cutoff.isChecked(),
            object_detection_threshold=self.object_threshold.spin.value() / 100,
            min_object_size=self.min_object_size.value(),
        )

    def dialog_directory(self):
        remembered = self.settings.value("file_dialog_directory", self.settings.value("last_input_directory", ""))
        for candidate in (remembered, Path.home() / "Downloads", Path.home()):
            if candidate and Path(candidate).is_dir():
                return str(Path(candidate).resolve())
        return str(Path.home())

    def remember_directory(self, path, *, folder=False):
        directory = Path(path) if folder else Path(path).parent
        if directory.is_dir():
            self.settings.setValue("file_dialog_directory", str(directory.resolve()))

    def open_file(self, title, filters, *, multiple=False, parent=None):
        chooser = QFileDialog.getOpenFileNames if multiple else QFileDialog.getOpenFileName
        chosen, _ = chooser(parent or self, title, self.dialog_directory(), filters)
        if chosen:
            self.remember_directory(chosen[0] if multiple else chosen)
        return chosen

    def select_folder(self, title):
        chosen = QFileDialog.getExistingDirectory(self, title, self.dialog_directory())
        if chosen:
            self.remember_directory(chosen, folder=True)
        return chosen

    def save_file(self, title, name, filters, suffix, *, suffixes=None):
        path, selected = QFileDialog.getSaveFileName(
            self, title, str(Path(self.dialog_directory()) / Path(name).name), filters
        )
        if not path:
            return ""
        self.remember_directory(path)
        allowed = suffixes or (suffix,)
        if Path(path).suffix.lower() not in allowed:
            extension = ".png" if "PNG" in selected else ".fits" if "FITS" in selected else suffix
            final_path = path + extension
            # The native dialog already confirms replacement of the selected path.
            # Confirm separately if adding an extension resolves to another existing file.
            if Path(final_path).exists() and QMessageBox.question(
                self, "Replace existing file?", f"{Path(final_path).name} already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return ""
            path = final_path
        return path

    def pick_source(self):
        paths = self.open_file(
            "Open recording or image sequence",
            "Imaging files (*.ser *.avi *.mov *.mp4 *.mkv *.png *.tif *.tiff *.fits *.fit *.fts *.jpg *.jpeg *.bmp);;All files (*)",
            multiple=True,
        )
        if paths:
            self.set_source(paths[0] if len(paths) == 1 else paths)

    def pick_folder(self):
        path = self.select_folder("Open image sequence folder")
        if path:
            self.set_source(path)

    def set_source(self, path):
        if self.job and self.job.isRunning():
            self.error("Wait for processing to finish or cancel it before opening another recording.")
            return
        try:
            source = open_source(path)
            try:
                frame = source.read(0)
                self.source_path = path
                self.manual_alignment_points = None
                self.last_frame_preview = None
                self.preparation_generation += 1
                gray_video = (source.pattern == "RGB" and frame.ndim == 3
                              and np.array_equal(frame[..., 0], frame[..., 1])
                              and np.array_equal(frame[..., 1], frame[..., 2]))
                self.source_info = dict(count=source.count, width=frame.shape[1], height=frame.shape[0],
                                        bits=source.bits, gray_video=gray_video)
                self.result, self.sample_result = None, None
                self.original, self.finished_image = None, None
                self.sharpen_sample_indices = None
                self.save_finished_button.setEnabled(False)
                self.sharpen_view.clear_image()
                self.sharpen_input_label.setText("Preview a sample or stack this recording to continue.")
                self.sharpen_histogram.curves = []
                self.sharpen_histogram.update()
                self.frame_view_mode.model().item(2).setEnabled(False)
                self.frame_view_mode.model().item(3).setEnabled(False)
                with QSignalBlocker(self.frame_view_mode):
                    self.frame_view_mode.setCurrentIndex(1)
                self.save_stack_button.setEnabled(False)
                self.to_sharpen_button.setEnabled(False)
                self.quality_plot.set_scores([])
                self.stack_button.setEnabled(not (self.job and self.job.isRunning()))
                self.sample_button.setEnabled(self.stack_button.isEnabled())
                self.frame_slider.blockSignals(True)
                try:
                    eligible = input_frame_range(source.count, self.options())
                except ValueError:
                    eligible = range(source.count)
                self.frame_slider.setRange(eligible.start, eligible.stop - 1)
                self.frame_slider.setValue(eligible.start)
                self.frame_slider.setEnabled(True)
                self.frame_slider.blockSignals(False)
                label = f"{len(path)} images" if isinstance(path, list) else Path(path).name
                depth = f"{source.bits}-bit" if source.bits else f"{frame.dtype.itemsize * 8}-bit float"
                self.source_label.setText(
                    f"{label} · {source.count:,} frames · {frame.shape[1]} × {frame.shape[0]} · {depth}"
                )
                self.source_label.setToolTip(
                    "Grayscale samples: if this is raw color camera footage, choose a Bayer pattern and inspect the preview."
                    if gray_video else "Source recording dimensions and pixel depth."
                )
            finally:
                source.close()
            self.nav.setCurrentRow(1)
            self.schedule_frame_preview()
        except Exception as e:
            self.error(str(e))

    def inspect_frame(self, index):
        if self.frame_view_mode.currentIndex() >= 2:
            self.frame_view_mode.setCurrentIndex(1)
        self.schedule_frame_preview()

    def preparation_changed(self, *_):
        if self.sender() in (self.target_combo, self.bayer_combo, self.crop_w, self.crop_h, self.ap_size):
            self.manual_alignment_points = None
        self.last_frame_preview = None
        self.stack_view.set_marker_editing(False)
        if self.source_info:
            try:
                self.options().validate()
                eligible = input_frame_range(self.source_info['count'], self.options())
                with QSignalBlocker(self.frame_slider):
                    self.frame_slider.setRange(eligible.start, eligible.stop - 1)
            except ValueError:
                # Leave the range controls editable while an incomplete range is being entered.
                pass
        self.preparation_generation += 1
        self.sample_result = None
        self.frame_view_mode.model().item(2).setEnabled(False)
        self.to_sharpen_button.setEnabled(False)
        if self.sender() is not self.keep_percent:
            self.quality_plot.set_scores([])
        with QSignalBlocker(self.frame_view_mode):
            self.frame_view_mode.setCurrentIndex(1)
        self.schedule_frame_preview()

    def schedule_frame_preview(self, *_):
        self.preview_generation += 1
        if self.source_path and self.frame_view_mode.currentIndex() < 2:
            self.last_frame_preview = None
            self.stack_view.set_marker_editing(False)
            self.preview_details.setText("Updating selected frame preview…")
            self.preview_timer.start()

    def update_frame_preview(self):
        if not self.source_path or self.frame_view_mode.currentIndex() >= 2:
            return
        if self.preview_worker and self.preview_worker.isRunning():
            self.preview_worker.cancel.set()
            self.preview_timer.start()
            return
        generation = self.preview_generation
        self.preview_worker = TaskWorker(
            preview_frame, self.source_path, self.frame_slider.value(), self.options(),
            prepared=self.frame_view_mode.currentIndex() == 1,
        )
        self.preview_worker.succeeded.connect(lambda result, g=generation: self.frame_preview_done(result, g))
        self.preview_worker.failed.connect(lambda message, g=generation: self.frame_preview_error(message, g))
        self.preview_worker.start()

    def frame_preview_error(self, message, generation):
        if generation == self.preview_generation and "cancelled" not in message.lower():
            self.stack_view.clear_image()
            self.preview_details.setText("Preview needs attention: " + message)

    def frame_preview_done(self, preview, generation):
        if generation != self.preview_generation or self.frame_view_mode.currentIndex() >= 2:
            return
        self.last_frame_preview = preview
        self.stack_view.set_image(preview.image, stretch=self.preview_brighten.isChecked())
        if self.show_alignment.isChecked():
            self.stack_view.set_markers(preview.points, preview.point_size)
        if self.show_object.isChecked():
            self.stack_view.set_object_bounds(preview.object_bounds)
        h, w = preview.image.shape[:2]
        note = "Original" if self.frame_view_mode.currentIndex() == 0 else "Prepared"
        self.preview_details.setText(
            f"{note} frame {preview.index + 1:,} of {self.source_info['count']:,} · {w} × {h}"
            + (f" · {len(preview.points)} alignment points" if self.show_alignment.isChecked() else "")
            + (" · grayscale AVI: choose a Bayer pattern for raw color" if self.source_info['gray_video']
               and self.bayer_combo.currentText() == "AUTO" else "")
            + (f" · Will reject: {preview.rejection_reason}" if preview.rejection_reason else
               " · Object not detected" if note == "Prepared" and self.show_object.isChecked()
               and preview.object_bounds is None and self.options().center_object else "")
        )
        self.to_sharpen_button.setEnabled(False)
        self.update_alignment_editing()
        count = len(preview.points)
        self.alignment_status.setText("Choose Prepared frame to see and edit alignment points." if note == "Original" else
            (f"Automatic grid: {count} points." if self.manual_alignment_points is None else f"Manual grid: {count} points.")
            + (" Click to add; right-click to remove." if self.edit_points.isChecked() else "")
            + (" No local points; stacking will use global alignment." if count == 0 else "")
        )

    def view_changed(self, *_):
        self.stack_view.set_marker_editing(False)
        self.preview_generation += 1
        mode = self.frame_view_mode.currentIndex()
        if mode < 2:
            self.to_sharpen_button.setEnabled(False)
            self.schedule_frame_preview()
            return
        result = self.sample_result if mode == 2 else self.result
        if result is None:
            return
        self.preview_timer.stop()
        self.stack_view.set_image(result.image, stretch=self.preview_brighten.isChecked())
        if self.show_alignment.isChecked():
            points = [(x * result.options.scale, y * result.options.scale) for x, y in result.alignment_points]
            self.stack_view.set_markers(points, (result.point_size or result.options.alignment_size) * result.options.scale)
        self.quality_plot.set_scores(result.quality, result.rejected_frames)
        label = "Sample preview" if mode == 2 else "Full stack"
        self.preview_details.setText(
            f"{label} · {len(result.selected):,} of {result.input_frames:,} sampled frames selected"
            if mode == 2 else f"Full stack · {len(result.selected):,} of {result.input_frames:,} frames selected"
        )
        if result.rejected_frames:
            self.preview_details.setText(self.preview_details.text() + f" · {len(result.rejected_frames):,} rejected")
        if mode == 2:
            self.preview_details.setText(self.preview_details.text() + " · approximate result, not the full recording")
        elif asdict(result.options) != asdict(self.options()):
            self.preview_details.setText(self.preview_details.text() + " · uses earlier settings")
        self.to_sharpen_button.setEnabled(True)

    def update_alignment_editing(self):
        enabled = (self.edit_points.isChecked() and self.local_alignment.isChecked()
                   and self.frame_view_mode.currentIndex() == 1 and self.last_frame_preview is not None)
        self.stack_view.set_marker_editing(enabled)

    def alignment_editing_changed(self, enabled):
        if enabled:
            self.local_alignment.setChecked(True)
            self.show_alignment.setChecked(True)
            self.frame_view_mode.setCurrentIndex(1)
        self.update_alignment_editing()

    def regenerate_alignment_points(self):
        self.manual_alignment_points = None
        self.local_alignment.setChecked(True)
        self.show_alignment.setChecked(True)
        self.preparation_changed()

    def clear_alignment_points(self):
        self.manual_alignment_points = []
        self.show_alignment.setChecked(True)
        self.manual_grid_changed()

    def manual_grid_changed(self):
        if self.last_frame_preview is None or self.frame_view_mode.currentIndex() != 1:
            self.preparation_changed()
            return
        self.preparation_generation += 1
        self.preview_generation += 1
        self.sample_result = None
        self.frame_view_mode.model().item(2).setEnabled(False)
        self.quality_plot.set_scores([])
        scale = self.options().scale
        preview = self.last_frame_preview
        preview.points = [(x * scale, y * scale) for x, y in self.manual_alignment_points]
        self.frame_preview_done(preview, self.preview_generation)

    def edit_alignment_point(self, x, y, remove):
        if not self.stack_view.marker_editing or self.last_frame_preview is None:
            return
        preview = self.last_frame_preview
        scale = self.options().scale
        points = ([(round(px / scale), round(py / scale)) for px, py in preview.points]
                  if self.manual_alignment_points is None else list(self.manual_alignment_points))
        x, y = round(x / scale), round(y / scale)
        radius = preview.point_size / scale / 2
        h, w = round(preview.image.shape[0] / scale), round(preview.image.shape[1] / scale)
        if remove:
            if not points:
                return
            candidates = [p for p in points if abs(p[0] - x) <= radius and abs(p[1] - y) <= radius]
            if not candidates:
                self.log("Right-click inside a point box to remove it.")
                return
            nearest = min(candidates, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)
            points.remove(nearest)
        else:
            if not (radius <= x <= w - radius and radius <= y <= h - radius):
                self.log("Place the point farther from the image boundary so its box fits inside the image.")
                return
            if (x, y) not in points:
                points.append((x, y))
        self.manual_alignment_points = points
        self.manual_grid_changed()

    def run_sample(self):
        if self.source_path:
            generation = self.preparation_generation
            self.start_job(preview_sample, (self.source_path, self.options(), self.sample_count.value()),
                           lambda result, g=generation: self.sample_done(result, g))

    def sample_done(self, result, generation):
        if generation != self.preparation_generation:
            self.log("Settings changed during the sample. Preview the sample again with the current settings.")
            return
        self.sample_result = result
        self.frame_view_mode.model().item(2).setEnabled(True)
        self.frame_view_mode.setCurrentIndex(2)
        self.view_changed()
        self.log(f"Sample preview ready · {result.input_frames} frames spread across the recording")

    def continue_to_sharpen(self):
        mode = self.frame_view_mode.currentIndex()
        result = self.sample_result if mode == 2 else self.result if mode == 3 else None
        if result is not None:
            self.set_sharpen_image(result.image, sample_indices=result.sample_indices)
            self.sharpen_input_label.setText(
                "Sample preview — approximate result" if result.sample_indices is not None else "Full recording stack"
            )
            self.nav.setCurrentRow(2)

    def pick_calibration(self, field):
        path = self.open_file(
            "Select calibration master", "Images (*.fits *.fit *.fts *.tif *.tiff *.png)"
        )
        if path:
            field.setText(path)

    def start_job(self, function, args, succeeded, kwargs=None):
        if self.job and self.job.isRunning():
            self.error("A processing job is already running. Wait or cancel it first.")
            return False
        self.job = TaskWorker(function, *args, **(kwargs or {}))
        self.job.progress.connect(self.job_progress)
        self.job.succeeded.connect(succeeded)
        self.job.failed.connect(self.job_error)
        self.job.finished.connect(self.job_finished)
        self.stack_button.setEnabled(False)
        self.sample_button.setEnabled(False)
        self.save_finished_button.setEnabled(False)
        self.batch_start.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.batch_cancel.setEnabled(True)
        self.progress.setValue(0)
        self.job.start()
        return True

    def job_progress(self, amount, message):
        self.progress.setValue(round(amount))
        self.batch_progress.setValue(round(amount))
        self.statusBar().showMessage(message)

    def job_error(self, message):
        if "cancelled" in message.lower():
            self.log(message)
        else:
            self.error(message)

    def job_finished(self):
        self.stack_button.setEnabled(self.source_path is not None)
        self.sample_button.setEnabled(self.source_path is not None)
        self.save_finished_button.setEnabled(self.original is not None)
        self.batch_start.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.batch_cancel.setEnabled(False)

    def cancel_processing(self):
        if self.job:
            self.job.cancel.set()

    def run_stack(self):
        if self.source_path is None:
            self.error("Open a recording or image sequence first.")
            return
        self.start_job(stack_source, (self.source_path, self.options()), self.stack_done)

    def stack_done(self, result):
        self.result = result
        self.frame_view_mode.model().item(3).setEnabled(True)
        self.frame_view_mode.setCurrentIndex(3)
        self.view_changed()
        self.save_stack_button.setEnabled(True)
        self.set_sharpen_image(result.image)
        self.sharpen_input_label.setText("Full recording stack")
        self.log(
            f"Stack complete · {len(result.selected):,} of {result.input_frames:,} frames · {len(result.alignment_points)} local points"
        )

    def prepare_export(self):
        if self.source_path is None:
            return
        path = self.save_file(
            "Export prepared frames", "prepared.ser", "SER recording (*.ser)", ".ser"
        )
        if path:
            self.start_job(
                export_prepared,
                (self.source_path, path, self.options()),
                lambda _: self.log("Prepared recording saved"),
                kwargs={"overwrite": True},
            )

    def master_export(self):
        if self.source_path is None:
            self.error("Open your dark or flat recording first.")
            return
        path = self.save_file(
            "Build calibration master from current input", "master.fits", "FITS image (*.fits)", ".fits"
        )
        if path:
            self.start_job(
                create_master, (self.source_path, path), lambda _: self.log("Calibration master saved"),
                kwargs={"overwrite": True},
            )

    def save_stack(self):
        if self.result:
            path = self.image_save_path("stack")
            if path:
                try:
                    self.result.save(path, overwrite=True)
                    self.log("Stack and processing report saved")
                except Exception as e:
                    self.error(str(e))

    def build_sharpen(self):
        page, layout = page_layout(
            "Sharpen",
            "Adjust wavelets, deconvolution, noise cleanup, and color. Compare with the original before exporting.",
        )
        row = QHBoxLayout()
        row.addWidget(button("Open stacked image…", self.pick_sharpen))
        self.before_checkbox = QCheckBox("Show original")
        self.before_checkbox.toggled.connect(self.show_finished_preview)
        row.addWidget(self.before_checkbox)
        row.addStretch()
        row.addWidget(button("Reset adjustments", self.reset_sharpen))
        layout.addLayout(row)
        self.sharpen_input_label = QLabel("Open an image or send a sample/full stack from Prepare & Stack.")
        self.sharpen_input_label.setProperty("secondary", True)
        layout.addWidget(self.sharpen_input_label)
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        self.sharpen_view = ImageView("Stack a recording or open an existing stacked image")
        self.sharpen_histogram = Histogram()
        ll.addWidget(self.sharpen_view, 1)
        ll.addWidget(self.sharpen_histogram)
        panel = QWidget()
        pl = QVBoxLayout(panel)
        wavelets = group("Wavelet detail")
        form = QFormLayout()
        self.wavelet_spins = []
        for i, label in enumerate(
            ("1 · Finest", "2 · Fine", "3 · Medium", "4 · Broad", "5 · Coarse", "6 · Largest")
        ):
            spin = number(-1, 8, 0, 2)
            spin.setSingleStep(0.1)
            spin.valueChanged.connect(self.schedule_sharpen)
            self.wavelet_spins.append(spin)
            form.addRow(label, spin)
        self.denoise_spin = number(0, 0.1, 0.003, 4)
        self.denoise_spin.setSingleStep(0.001)
        self.denoise_spin.setToolTip(
            "Suppresses small wavelet details before sharpening. A high value can remove most of the sharpening effect."
        )
        form.addRow("Noise threshold", self.denoise_spin)
        wavelets.layout().addLayout(form)
        pl.addWidget(wavelets)
        deconv = group("Deconvolution")
        form = QFormLayout()
        self.rl_iterations = integer(0, 100, 0)
        self.rl_sigma = number(0.3, 5, 1, 2, " px")
        form.addRow("RL iterations", self.rl_iterations)
        form.addRow("Blur radius", self.rl_sigma)
        deconv.layout().addLayout(form)
        pl.addWidget(deconv)
        ai_cleanup = group("AI noise cleanup · FFDNet")
        hint = QLabel("Applied after sharpening. Strength 0 turns it off. Runs on your computer.")
        hint.setWordWrap(True)
        hint.setProperty("secondary", True)
        ai_cleanup.layout().addWidget(hint)
        form = QFormLayout()
        self.ai_denoise_amount = SliderControl(0, 100, 0, "AI denoise strength")
        self.ai_denoise_amount.spin.setSuffix(" %")
        self.ai_denoise_amount.setToolTip(
            "Blends noise cleanup into the sharpened image. Start low and compare fine detail with strength 0."
        )
        self.ai_denoise_noise = SliderControl(0, 50, 3, "AI noise level")
        self.ai_denoise_noise.setToolTip(
            "How much grain the model should remove. Increase gradually; high levels can soften fine detail."
        )
        form.addRow("Strength", self.ai_denoise_amount)
        form.addRow("Noise level", self.ai_denoise_noise)
        ai_cleanup.layout().addLayout(form)
        pl.addWidget(ai_cleanup)
        self.ai_denoise_amount.valueChanged.connect(self.schedule_sharpen)
        self.ai_denoise_noise.valueChanged.connect(self.schedule_sharpen)
        color = group("Color & tone")
        form = QFormLayout()
        self.gamma_spin = number(0.1, 5, 1)
        self.saturation_spin = number(0, 3, 1)
        form.addRow("Gamma", self.gamma_spin)
        form.addRow("Saturation", self.saturation_spin)
        self.balance_spins = [number(0.1, 3, 1) for _ in range(3)]
        for name, spin in zip(("Red balance", "Green balance", "Blue balance"), self.balance_spins):
            form.addRow(name, spin)
        self.rgb_alignment = QCheckBox("Align RGB channels")
        form.addRow(self.rgb_alignment)
        color.layout().addLayout(form)
        pl.addWidget(color)
        for spin in [
            self.denoise_spin,
            self.rl_iterations,
            self.rl_sigma,
            self.gamma_spin,
            self.saturation_spin,
            *self.balance_spins,
        ]:
            spin.valueChanged.connect(self.schedule_sharpen)
        self.rgb_alignment.toggled.connect(self.schedule_sharpen)
        pl.addStretch()
        split.addWidget(left)
        split.addWidget(scroll_panel(panel))
        split.setStretchFactor(0, 1)
        layout.addWidget(split, 1)
        actions = QHBoxLayout()
        self.save_finished_button = button("Export finished image…", self.save_finished, True)
        self.save_finished_button.setEnabled(False)
        actions.addWidget(self.save_finished_button, 1)
        actions.addWidget(button("Save sharpening preset…", self.save_preset))
        actions.addWidget(button("Load sharpening preset…", self.load_preset))
        layout.addLayout(actions)
        return page

    def finish_options(self):
        return {
            "gains": [s.value() for s in self.wavelet_spins],
            "denoise": self.denoise_spin.value(),
            "rl_iterations": self.rl_iterations.value(),
            "rl_sigma": self.rl_sigma.value(),
            "gamma": self.gamma_spin.value(),
            "saturation": self.saturation_spin.value(),
            "balance": [s.value() for s in self.balance_spins],
            "align_rgb": self.rgb_alignment.isChecked(),
            "ai_denoise_amount": self.ai_denoise_amount.spin.value() / 100,
            "ai_denoise_noise": self.ai_denoise_noise.spin.value(),
        }

    def pick_sharpen(self):
        path = self.open_file(
            "Open stacked image", "Images (*.tif *.tiff *.fits *.fit *.fts *.png)"
        )
        if path:
            try:
                self.set_sharpen_image(normalized(read_image(path)))
                self.sharpen_input_label.setText(Path(path).name)
                self.nav.setCurrentRow(2)
            except Exception as e:
                self.error(str(e))

    def set_sharpen_image(self, image, sample_indices=None):
        self.sharpen_sample_indices = sample_indices
        self.save_finished_button.setEnabled(not (self.job and self.job.isRunning()))
        self.original = np.asarray(image, dtype=np.float32).copy()
        self.finished_image = self.original.copy()
        self.show_finished_preview()
        self.schedule_sharpen()

    def schedule_sharpen(self, *_):
        self.finish_generation += 1
        if hasattr(self, "sharpen_timer"):
            self.sharpen_timer.start()

    def update_sharpen(self):
        if self.original is None:
            return
        if self.sharpen_worker and self.sharpen_worker.isRunning():
            self.sharpen_timer.start()
            return
        generation = self.finish_generation
        image, options = self.original.copy(), self.finish_options()
        self.sharpen_worker = TaskWorker(lambda progress, cancel: finish_image(image, **options))
        self.sharpen_worker.succeeded.connect(lambda result, g=generation: self.sharpen_done(result, g))
        self.sharpen_worker.failed.connect(self.error)
        self.sharpen_worker.start()

    def sharpen_done(self, image, generation):
        if generation == self.finish_generation:
            self.finished_image = image
            self.show_finished_preview()

    def show_finished_preview(self, *_):
        image = self.original if self.before_checkbox.isChecked() else self.finished_image
        if image is not None:
            self.sharpen_view.set_image(image)
            self.sharpen_histogram.set_image(image)

    def reset_sharpen(self):
        self.apply_finish_options(
            {
                "gains": [0] * 6,
                "denoise": 0.003,
                "rl_iterations": 0,
                "rl_sigma": 1.0,
                "gamma": 1.0,
                "saturation": 1.0,
                "balance": [1] * 3,
                "align_rgb": False,
            }
        )

    def apply_finish_options(self, values):
        for spin, value in zip(self.wavelet_spins, values.get("gains", [0] * 6)):
            spin.setValue(float(value))
        for key, spin in [
            ("denoise", self.denoise_spin),
            ("rl_iterations", self.rl_iterations),
            ("rl_sigma", self.rl_sigma),
            ("gamma", self.gamma_spin),
            ("saturation", self.saturation_spin),
        ]:
            if key in values:
                spin.setValue(values[key])
        for spin, value in zip(self.balance_spins, values.get("balance", [1] * 3)):
            spin.setValue(float(value))
        self.rgb_alignment.setChecked(bool(values.get("align_rgb", False)))
        self.ai_denoise_amount.set_value(float(values.get("ai_denoise_amount", 0)) * 100)
        self.ai_denoise_noise.set_value(float(values.get("ai_denoise_noise", 3)))
        self.schedule_sharpen()

    def save_preset(self):
        path = self.save_file(
            "Save sharpening preset", "sharpening.json", "JSON (*.json)", ".json"
        )
        if path:
            try:
                Path(path).write_text(json.dumps(self.finish_options(), indent=2), encoding="utf8")
            except Exception as e:
                self.error(str(e))

    def load_preset(self):
        path = self.open_file("Open sharpening preset", "JSON (*.json)")
        if path:
            try:
                self.apply_finish_options(json.loads(Path(path).read_text(encoding="utf8")))
            except Exception as e:
                self.error(f"Cannot load preset: {e}")

    def image_save_path(self, name):
        return self.save_file(
            "Export image",
            name + ".tif",
            "16-bit TIFF (*.tif);;16-bit PNG (*.png);;Float FITS (*.fits)",
            ".tif", suffixes=(".tif", ".tiff", ".png", ".fits", ".fit", ".fts"),
        )

    def export_dialog(self, image, name):
        path = self.image_save_path(name)
        if path:
            try:
                write_image(path, image, overwrite=True)
                self.log("Image saved: " + path)
            except Exception as e:
                self.error(str(e))

    def save_finished(self):
        if self.original is None:
            self.error("Stack a recording or open an image in Sharpen first.")
            return
        # Recompute with current settings so an export cannot race a pending preview.
        sample_indices = self.sharpen_sample_indices
        path = self.image_save_path("planet-sample-preview" if sample_indices is not None else "planet-finished")
        if path:
            image, options = self.original.copy(), self.finish_options()

            def export(progress, cancel):
                result = finish_image(image, **options)
                if cancel.is_set():
                    raise Cancelled("Export cancelled.")
                write_image(path, result, overwrite=True)
                Path(path + ".json").write_text(
                    json.dumps({"sharpening": options, "sample_source_frame_indices": sample_indices}, indent=2), encoding="utf8"
                )
                return path

            self.start_job(export, (), lambda p: self.log("Finished image and settings saved: " + p))

    def build_batch(self):
        page, layout = page_layout(
            "Batch Queue",
            "Process multiple recordings with the current Prepare & Stack and Sharpen settings. Each job writes its own image and report.",
        )
        row = QHBoxLayout()
        row.addWidget(button("Add recordings…", self.add_batch))
        row.addWidget(button("Remove selected", self.remove_batch))
        row.addStretch()
        row.addWidget(button("Output folder…", self.choose_batch_folder))
        layout.addLayout(row)
        self.batch_output_label = QLabel("Output: " + self.batch_directory)
        self.batch_output_label.setWordWrap(True)
        layout.addWidget(self.batch_output_label)
        self.batch_table = QTableWidget(0, 2)
        self.batch_table.setHorizontalHeaderLabels(["Recording", "Status"])
        self.batch_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.batch_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.batch_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.batch_table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.batch_table, 1)
        row = QHBoxLayout()
        self.batch_start = button("Run queue", self.run_batch, True)
        self.batch_cancel = button("Cancel queue", self.cancel_processing)
        self.batch_cancel.setEnabled(False)
        row.addWidget(self.batch_start)
        row.addWidget(self.batch_cancel)
        self.batch_progress = QProgressBar()
        row.addWidget(self.batch_progress, 1)
        layout.addLayout(row)
        return page

    def add_batch(self):
        paths = self.open_file(
            "Add recordings to queue", "Recordings (*.ser *.avi *.mov *.mp4 *.mkv)", multiple=True
        )
        for path in paths:
            if path in self.batch_paths:
                continue
            self.batch_paths.append(path)
            row = self.batch_table.rowCount()
            self.batch_table.insertRow(row)
            self.batch_table.setItem(row, 0, QTableWidgetItem(path))
            self.batch_table.setItem(row, 1, QTableWidgetItem("Queued"))

    def remove_batch(self):
        if self.job and self.job.isRunning():
            return
        rows = sorted({item.row() for item in self.batch_table.selectedItems()}, reverse=True)
        for row in rows:
            self.batch_paths.pop(row)
            self.batch_table.removeRow(row)

    def choose_batch_folder(self):
        path = self.select_folder("Select queue output folder")
        if path:
            self.batch_directory = path
            self.settings.setValue("batch_output_directory", path)
            self.batch_output_label.setText("Output: " + path)

    def run_batch(self):
        if not self.batch_paths:
            self.error("Add at least one recording to the queue.")
            return
        paths, directory, stack_options, finish_options = (
            list(self.batch_paths),
            Path(self.batch_directory),
            self.options(),
            self.finish_options(),
        )

        def process(progress, cancel):
            reports = []
            directory.mkdir(parents=True, exist_ok=True)
            for i, path in enumerate(paths):
                if cancel.is_set():
                    raise Cancelled("Queue cancelled.")
                stem = Path(path).stem
                output = directory / (stem + "-stack.tif")
                index = 1
                while output.exists() or output.with_suffix(".tif.json").exists():
                    output = directory / f"{stem}-{index}-stack.tif"
                    index += 1
                try:
                    result = stack_source(
                        path,
                        stack_options,
                        lambda amount, text: progress(
                            (i * 100 + amount) / len(paths), f"{i + 1}/{len(paths)} · {text}"
                        ),
                        cancel,
                    )
                    result.save(output)
                    finished = finish_image(result.image, **finish_options)
                    final_path = output.with_name(output.stem.replace("-stack", "-finished") + ".tif")
                    write_image(final_path, finished)
                    final_path.with_suffix(".tif.json").write_text(
                        json.dumps({"sharpening": finish_options}, indent=2), encoding="utf8"
                    )
                    reports.append((path, "Saved " + final_path.name))
                except Cancelled:
                    raise
                except Exception as e:
                    reports.append((path, "Failed: " + str(e)))
            return reports

        self.start_job(process, (), self.batch_done)

    def batch_done(self, reports):
        for path, status in reports:
            if path in self.batch_paths:
                self.batch_table.setItem(self.batch_paths.index(path), 1, QTableWidgetItem(status))
        self.log(
            f"Queue finished · {sum(s.startswith('Saved') for _, s in reports)} of {len(reports)} succeeded"
        )

    def build_support(self):
        page, layout = page_layout(
            "Camera support",
            "Camera drivers, connection requirements, and troubleshooting.",
        )
        guide = QTextBrowser()
        guide.setOpenExternalLinks(True)
        guide.setHtml("""<h2>Getting started</h2><p>1. In <b>Capture</b>, scan and connect a camera, choose a mode, start preview, then record SER.
        Try the simulator to practice the entire workflow.</p><p>2. Send the recording to <b>Prepare & Stack</b>. Choose Planet for object centering,
        or Moon / Sun for surface images. Keep the best 25% as a starting point and run Align & Stack.</p>
        <p>3. In <b>Sharpen</b>, increase the fine wavelet layers gradually. Use Show original to compare. Export TIFF, PNG, or FITS.</p>
        <p>To change capture resolution, color/mono, bit depth or frame rate, press <b>Stop live view</b>,
        adjust the settings, then <b>Start live view</b>. The camera stays connected. Stopping live view finishes an active recording.</p>
        <h2>Camera connections</h2><p><b>Direct UVC:</b> raw Bayer, mono, RGB, YUV, and MJPEG modes on macOS and Linux.
        The macOS USB interface fix from oaCapture is included. NexImage 10 GRBG is supported.</p>
        <p><b>System cameras:</b> DirectShow on Windows, AVFoundation on macOS, V4L2 on Linux. Installed system drivers are required.
        These paths usually deliver converted 8-bit color rather than sensor raw data.</p>
        <p><b>ZWO ASI / QHY:</b> select the matching vendor driver library in Camera settings. Its architecture must match the app.
        Vendor binaries are supplied by the manufacturer and are not bundled in this release.</p>
        <p><b>INDI:</b> connect to a running INDI server (normally port 7624). FITS exposures from its camera drivers are supported.</p>
        <p><b>ASCOM Alpaca:</b> connect to an Alpaca server. ImageBytes and JSON images are supported. This also allows access to
        Windows ASCOM cameras through ASCOM Remote. INDI and Alpaca throughput depends on the server and camera.</p>
        <h2>If connection fails</h2><p>Close other camera applications, reconnect USB directly, and scan again. On Linux, grant your account
        access to the camera with a udev rule. For system cameras, allow camera access in your OS privacy settings.</p>
        <p>Occasional damaged UVC frames are skipped. Repeated damaged frames stop live view so you can choose another mode.
        Each recording has a <b>.ser.json</b> report beside it with duration, skipped frames, stopping reason and errors.
        The diagnostic log below retains messages from previous sessions. Use <b>Save diagnostics</b> to keep a copy.</p>
        <p>Camera discovery does not prove every model works. See the repository's camera support table for tested hardware and driver requirements.</p>
        <h2>About the processing</h2><p>Local alignment uses overlapping patches and ranks frames independently at each patch.
        Enlarged outputs use Lanczos resampling. This release does not implement rotational derotation or drizzle reconstruction.</p>
        <p><a href="https://github.com/BrainBrian825/planetary-studio">Source code, releases, and camera support documentation</a></p>""")
        layout.addWidget(guide, 1)
        layout.addWidget(button("Configure camera connections…", self.configure_cameras))
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMaximumBlockCount(2000)
        self.diagnostics.setPlainText(self.diagnostic_log.read())
        self.diagnostics.setMaximumHeight(150)
        self.diagnostics.setPlaceholderText("Camera discovery and connection messages will appear here.")
        layout.addWidget(self.diagnostics)
        layout.addWidget(button("Save diagnostics…", self.save_diagnostics))
        return page

    def save_diagnostics(self):
        path = self.save_file("Save diagnostics", "planetary-studio-diagnostics.txt", "Text file (*.txt)", ".txt")
        if path:
            try:
                Path(path).write_text(self.diagnostics.toPlainText(), encoding="utf8")
                self.log("Diagnostics saved: " + path)
            except OSError as e:
                self.error("Could not save diagnostics: " + str(e))

    def configure_cameras(self):
        if self.camera_worker and self.camera_worker.isRunning():
            self.error("Disconnect the active camera before changing driver settings.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Camera connections")
        dialog.resize(620, 300)
        layout, form = QVBoxLayout(dialog), QFormLayout()
        fields = {}
        for key, label in [
            ("ASI_sdk", "ZWO ASI library"),
            ("QHY_sdk", "QHY library"),
            ("indi", "INDI host:port"),
            ("alpaca", "Alpaca URL"),
        ]:
            field = QLineEdit(self.camera_settings.get(key, ""))
            fields[key] = field
            if key.endswith("_sdk"):
                row = QHBoxLayout()
                row.addWidget(field, 1)

                def pick(checked=False, f=field):
                    path = self.open_file(
                        "Select native vendor library",
                        "Libraries (*.dylib *.so *.so.* *.dll);;All files (*)",
                        parent=dialog,
                    )
                    if path:
                        f.setText(path)

                row.addWidget(button("Browse…", pick))
                form.addRow(label, row)
            else:
                form.addRow(label, field)
        fields["indi"].setPlaceholderText("localhost:7624")
        fields["alpaca"].setPlaceholderText("http://localhost:11111")
        layout.addLayout(form)
        hint = QLabel(
            "Leave a connection blank to skip it when scanning. Choose the vendor library for your operating system and CPU."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(button("Save connections", dialog.accept, True))
        if dialog.exec() == QDialog.Accepted:
            self.camera_settings = {key: field.text().strip() for key, field in fields.items()}
            self.settings.setValue("camera_settings", json.dumps(self.camera_settings))
            self.scan_cameras()

    def save_project(self):
        path = self.save_file(
            "Save imaging project",
            self._project_path or "project.planetary.json",
            "Planetary project (*.json)",
            ".json",
        )
        if not path:
            return
        try:
            Path(path).write_text(
                json.dumps(
                    {
                        "version": 1,
                        "source": self.source_path,
                        "stack": asdict(self.options()),
                        "sharpen": self.finish_options(),
                        "batch": self.batch_paths,
                        "batch_output": self.batch_directory,
                    },
                    indent=2,
                ),
                encoding="utf8",
            )
            self._project_path = path
            self.log("Project saved. Source recordings remain at their original paths.")
        except Exception as e:
            self.error(str(e))

    def load_project(self):
        if self.job and self.job.isRunning():
            self.error("Wait for processing to finish or cancel it before opening another project.")
            return
        path = self.open_file("Open imaging project", "Planetary project (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf8"))
            if data.get("version") != 1:
                raise ValueError("Unsupported project version.")
            options = StackOptions(**data["stack"])
            options.validate()
            self.keep_percent.setValue(options.keep_percent)
            self.bayer_combo.setCurrentText(options.bayer)
            self.target_combo.setCurrentIndex(0 if options.center_object else 1)
            self.crop_w.setValue(options.crop_width)
            self.crop_h.setValue(options.crop_height)
            self.dark_path.setText(options.dark_path)
            self.flat_path.setText(options.flat_path)
            self.hot_pixels.setChecked(options.remove_hot_pixels)
            self.brightness.setChecked(options.normalize_brightness)
            self.local_alignment.setChecked(options.local_alignment)
            self.ap_size.setValue(options.alignment_size)
            self.ap_min_brightness.set_value(options.alignment_min_brightness * 100)
            self.quality_mode.setCurrentIndex(0 if options.local_quality else 1)
            self.scale_combo.setCurrentIndex((1.0, 1.5, 2.0).index(options.scale))
            self.first_frame.setValue(options.first_frame)
            self.last_frame.setValue(options.last_frame)
            self.quality_method.setCurrentIndex(self.quality_method.findData(options.quality_method))
            self.quality_noise.setValue(options.quality_noise_sigma)
            self.reject_missing.setChecked(options.reject_missing_object)
            self.reject_cutoff.setChecked(options.reject_cutoff_object)
            self.object_threshold.set_value(options.object_detection_threshold * 100)
            self.min_object_size.setValue(options.min_object_size)
            self.apply_finish_options(data.get("sharpen", {}))
            if data.get("source"):
                self.set_source(data["source"])
            self.manual_alignment_points = ([tuple(p) for p in options.manual_alignment_points]
                                            if options.manual_alignment_points is not None else None)
            self.schedule_frame_preview()
            self.batch_paths = list(data.get("batch", []))
            self.batch_table.setRowCount(len(self.batch_paths))
            for i, p in enumerate(self.batch_paths):
                self.batch_table.setItem(i, 0, QTableWidgetItem(p))
                self.batch_table.setItem(i, 1, QTableWidgetItem("Queued"))
            self.batch_directory = data.get("batch_output", self.batch_directory)
            self.batch_output_label.setText("Output: " + self.batch_directory)
            self._project_path = path
            self.log("Project loaded")
        except Exception as e:
            self.error(f"Cannot load project: {e}")

    def closeEvent(self, event):
        self.sharpen_timer.stop()
        self.preview_timer.stop()
        for worker in (self.job, self.scan_worker, self.sharpen_worker, self.preview_worker):
            if worker and worker.isRunning():
                worker.cancel.set()
        if self.camera_worker and self.camera_worker.isRunning():
            self.camera_worker.stop_event.set()
        for worker in (self.camera_worker, self.job, self.scan_worker, self.sharpen_worker, self.preview_worker):
            if worker and worker.isRunning() and not worker.wait(12000):
                self.log("Finishing camera or processing cleanup. Try closing again in a moment.")
                event.ignore()
                return
        event.accept()


def run():
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Planetary Studio")
    app.setOrganizationName("PlanetaryStudio")
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setDesktopFileName("planetary-studio")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    return app.exec()
