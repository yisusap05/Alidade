from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QListWidgetItem

from ...phone import Bridge, addresses
from .. import motion
from ..controls import Button, Choice, List
from .base import Editor, to_qimage, label


class Phone(Editor):
    title = "Send and receive with your phone"
    save_text = "Open the folder"
    close_text = "Close"
    open_wheel = Signal(object)
    _received = Signal(object)
    _change_made = Signal()
    _text_arrives = Signal(str)

    def build(self) -> None:
        self.setWindowTitle(self.title)
        self.resize(860, 640)
        self.bridge: Bridge | None = None
        self.received_files: list[Path] = []
        self._tmp: tempfile.TemporaryDirectory | None = None
        self.folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
        self._received.connect(self._new_item)
        self._change_made.connect(self._changed)
        self._text_arrives.connect(self._text)

        self.center.addStretch(1)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.center.addWidget(self.qr)
        self.guide = label("", "sectionTitle")
        self.guide.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.center.addWidget(self.guide)
        self.listing = List()
        self.listing.setAccessibleName("Received from phone")
        self.listing.itemDoubleClicked.connect(lambda i: self._open_one_file(i.data(Qt.ItemDataRole.UserRole)))
        self.listing.hide()
        self.center.addWidget(self.listing, 3)
        self.center.addStretch(1)

        self.panel.addWidget(label("The phone and this PC must be on the same Wi-Fi. There's nothing to install on the phone."))
        self.network = Choice()
        self.network.setAccessibleName("Network to connect through")
        for ip in addresses():
            self.network.addItem(ip)
        self.network.currentTextChanged.connect(lambda _t: self._launch())
        self.network.setVisible(self.network.count() > 1)
        self.panel.addWidget(self.network)
        self.state = label("", "sectionTitle")
        self.panel.addWidget(self.state)
        self.other = Button("Connect another phone")
        self.other.clicked.connect(self._other)
        self.panel.addWidget(self.other)
        self.cut_at = Button("Disconnect")
        self.cut_at.clicked.connect(lambda: self.bridge and self.bridge.disconnect_all())
        self.panel.addWidget(self.cut_at)
        self.panel.addSpacing(8)
        self.panel.addWidget(label("Send a text or link", "sectionTitle"))
        row = QHBoxLayout()
        self.field_name = QLineEdit()
        self.field_name.setAccessibleName("Text for the phone")
        self.field_name.returnPressed.connect(self._send_off)
        row.addWidget(self.field_name, 1)
        send_off = Button("Send")
        send_off.clicked.connect(self._send_off)
        row.addWidget(send_off)
        self.panel.addLayout(row)
        self.panel.addSpacing(8)
        self.convert = Button("Convert what was received")
        self.convert.clicked.connect(lambda: self.open_wheel.emit([r for r in self.received_files if r.exists()]))
        self.panel.addWidget(self.convert)
        self.panel.addStretch(1)
        self.panel.addWidget(label("Nothing goes out to the internet, and it stops when you close this window. Use it on your own Wi-Fi, not a public one: the connection isn't encrypted. "
                                      "If Windows asks, allow access on private networks."))
        self._with_qr = True
        self._before: set[str] = set()
        self._clock = QTimer(self, interval=300)
        self._clock.timeout.connect(self._progress)
        self._clock.start()
        if any(r.is_dir() for r in self.paths):
            self.guide.setText("Preparing the folders…")
            self._tmp = tempfile.TemporaryDirectory(prefix="alidade-phone-", ignore_cleanup_errors=True)
            self.in_background(self._pack, self._packed)
        else:
            self._packed(self.paths)

    def _pack(self) -> list[Path]:
        from ...tools.files import compress

        output = []
        for n, path in enumerate(self.paths):
            if path.is_dir():
                inside = Path(self._tmp.name) / str(n)
                inside.mkdir()
                path = compress([path], inside / f"{path.name}.zip")
            output.append(path)
        return output

    def _packed(self, files: list[Path]) -> None:
        self.files = files
        self._launch()

    def _launch(self) -> None:
        if self.bridge is not None:
            self.bridge.close_it()
            self.bridge = None
        ip = self.network.currentText()
        if ip:
            try:
                self.bridge = Bridge(ip, self.files, self.folder, self._received.emit, self._change_made.emit, self._text_arrives.emit)
            except OSError as e:
                self.notify(f"Couldn't open the connection: {e}")
        self._with_qr = True
        self._view()

    def failure(self, text: str) -> None:
        super().failure(text)
        self.guide.setText("Couldn't prepare the files.")

    @motion.softly()
    def _view(self) -> None:
        p = self.bridge
        self.convert.setEnabled(bool(self.received_files))
        if p is None:
            self.qr.clear()
            self.guide.setText("This PC isn't on any network.\nConnect it to Wi-Fi and open this window again.")
            self.other.hide()
            self.cut_at.hide()
            return
        if not p.phones:
            self._with_qr = True
        self.qr.setVisible(self._with_qr)
        if self._with_qr:
            self._paint_qr(p.link)
            n = len(p.shared_files)
            self.guide.setText("Scan it with your phone's camera" + (f"\nto get {n} file{'s' * (n > 1)}" if n else "\nto send files here"))
        else:
            self.guide.setText("Received in Downloads" if self.received_files else "Connected. Continue on the phone.")
        names = ", ".join(p.phones.values())
        self.state.setText(f"Connected: {names}" if names else "Waiting for the phone")
        self.other.setVisible(bool(p.phones) and not self._with_qr)
        self.cut_at.setVisible(bool(p.phones))
        downloaded = sum(1 for c in p.shared_files if c.downloads)
        if downloaded:
            self.notify(f"{downloaded} of {len(p.shared_files)} files saved on the phone.")

    def _changed(self) -> None:
        now = set(self.bridge.phones) if self.bridge else set()
        if now - self._before:
            self._with_qr = False
        self._before = now
        self._view()

    def _paint_qr(self, link: str) -> None:
        if getattr(self, "_painted", "") == link:
            return
        from ...tools.image import qr_code

        self._painted = link
        self.qr.setPixmap(QPixmap.fromImage(to_qimage(qr_code(link, 330))))

    def _other(self) -> None:
        if self.bridge:
            self.bridge.new_link()
        self._with_qr = True
        self._view()

    def _progress(self) -> None:
        p = self.bridge
        if p is None:
            return
        if p.uploading:
            self.notify("Receiving " + ", ".join(f"{n} {f:.0%}" for n, f in list(p.uploading.values())))
            self._receiving = True
        elif getattr(self, "_receiving", False):
            self._receiving = False
            self.notify("")

    def _new_item(self, path: Path) -> None:
        self.received_files.append(path)
        element = QListWidgetItem(path.name)
        element.setData(Qt.ItemDataRole.UserRole, path)
        element.setToolTip("Double-click to see it in its folder")
        self._append_item(element)

    def _text(self, text: str) -> None:
        element = QListWidgetItem(f"“{text[:300]}”  ·  double-click to copy")
        element.setData(Qt.ItemDataRole.UserRole, text)
        self._append_item(element)

    def _append_item(self, element: QListWidgetItem) -> None:
        self.listing.addItem(element)
        self.listing.scrollToBottom()
        self.listing.show()
        self._view()

    def _open_one_file(self, datum_value: object) -> None:
        if isinstance(datum_value, str):
            QGuiApplication.clipboard().setText(datum_value)
            self.notify("Text copied.")
        elif isinstance(datum_value, Path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(datum_value.parent)))

    def _send_off(self) -> None:
        if self.bridge and self.field_name.text().strip():
            self.bridge.text = self.field_name.text().strip()
            self.field_name.clear()
            self.notify("Text sent: it's now showing on the phone.")

    def save(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        self._clock.stop()
        if self.bridge is not None:
            self.bridge.close_it()
            self.bridge = None
        if self._tmp is not None:
            self._tmp.cleanup()
