"""Guided station relay identification and live confirmation."""
from contextlib import contextmanager
from dataclasses import dataclass
import getpass
from threading import Event

from PySide6 import QtCore, QtWidgets

from rapidpy_common.adwin_af import AdwinError, AdwinRelayInterlockError, WIRING_CHANGED
from rapidpy_common.af_diagnostic_safety import _leased_diagnostic, ManualAdwinDiagnostic, recover_af_diagnostic
from rapidpy_common.af_relay_widget import RelayRoleTable, wiring_words
from rapidpy_common.glass import set_status_chip
from rapidpy_common.relay_wiring import ROLE_LABELS, RelayWiring, relay_wiring_path, save_relay_wiring


class _RelayStep(QtCore.QThread):
    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action
        self.error = None

    def run(self):
        try:
            self.action()
        except Exception as exc:
            self.error = exc


def _station_file():
    try:
        return relay_wiring_path().read_bytes()
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class RelayRows:
    roles: tuple[str, ...]
    observed_low: tuple[bool | None, ...]

    def __post_init__(self):
        if len(self.roles) != 6 or len(self.observed_low) != 6 or any(
                value is not None and type(value) is not bool for value in self.observed_low):
            raise ValueError("Provide one role and observation for each bit from 0 to 5.")

    def off_word(self, saved):
        # Unchecked lines retain the saved level during identification.
        return sum(1 << bit for bit, low in enumerate(self.observed_low)
                   if low is True or (low is None and self.roles[bit] != "unused" and bit in saved.active_low))

    def proposal(self):
        missing = [str(bit) for bit, role in enumerate(self.roles)
                   if role != "unused" and self.observed_low[bit] is None]
        if missing:
            raise ValueError("Record the observed relay level for bits " + ", ".join(missing) + ".")
        wiring = RelayWiring(self.roles, active_low=tuple(
            bit for bit, low in enumerate(self.observed_low) if low is True))
        wiring.require_known_roles()
        return wiring


class RelayTestSession(ManualAdwinDiagnostic):
    """One lease from preflight through verified dismissal or save."""

    def __init__(self, controller, cap):
        super().__init__(controller)
        self.cap = cap
        self.initial_file = _station_file()
        self.armed = False
        self.confirmed = None
        self.saved = False
        self.cancelled = Event()
        self.readbacks = []

    def check_file(self):
        if _station_file() != self.initial_file:
            raise AdwinRelayInterlockError(WIRING_CHANGED)

    @contextmanager
    def _operation(self, operation):
        with self.store.operation_lease():
            if self.store.pending() is not None:
                raise AdwinRelayInterlockError("Recover the unfinished hardware operation before relay testing.")
            self.check_file()
            self.controller.board.relay_wiring()
            self.controller.verify_relay_setup_ready(require_zero=False)
            wiring = self.controller.board.output_wiring
            actual = self.controller.get_digout()
            if wiring.logical_mask(actual) & wiring.irm_mask:
                raise AdwinRelayInterlockError("Pulse/IRM relay active. Verify pulse outputs off first.")
            if operation["initial_request"]["raw_test"]:
                if actual != wiring.safe_off_word:
                    raise AdwinRelayInterlockError("Recover Outputs Off before arming raw relay tests.")
                self.previous = (actual, actual)
            with _leased_diagnostic(self.controller, operation, self.store, setup=self) as observations:
                yield observations
            if self.confirmed is not None:
                self.check_file()
                try:
                    if self.cancelled.is_set():
                        raise AdwinError("Save cancelled during verification.")
                    save_relay_wiring(self.confirmed)
                except (OSError, ValueError, AdwinError):
                    # Restore the old cutoff under a fresh latch without
                    # surrendering ownership if publication fails.
                    with _leased_diagnostic(self.controller, operation, self.store):
                        raise
                self.saved = True

    def _initialize(self, operation):
        self.controller.recover_safe_field(clear_relays=False)
        self.controller.verify_relay_setup_ready()

    def start(self, *, amplifier_off, pulse_off, proposal=None):
        if self.active:
            raise AdwinRelayInterlockError("Finish the active relay test first.")
        if amplifier_off is not True or pulse_off is not True:
            raise AdwinRelayInterlockError("Switch amplifier drive and pulse/IRM supply off before testing.")
        raw = proposal is None
        # Without a file, retain the guided wizard's original proposed cutoff.
        rollback = proposal if not raw and self.initial_file is None else self.controller.board.output_wiring
        self.confirmed = None
        self.readbacks.clear()

        def ready():
            self.check_file()
            if raw:
                if self.controller.get_digout() != self.previous[1]:
                    raise AdwinRelayInterlockError("Relay readback changed during setup. Recover Outputs Off.")
                return rollback.evidence(self.previous[1])
            return self.controller.test_relay_setup_bit(proposal, 0)

        self.write(dict(action="wiring_setup_preflight", drive_mode="limited", drive_limit_v=self.cap,
                        amplifier_drive_off_attested=True, pulse_off_attested=True, raw_test=raw,
                        wiring=rollback.to_dict(), proposal=proposal.to_dict() if proposal else None), ready)
        self.armed = raw

    def raw(self, rows, bit=None, high=None):
        if not self.armed or not self.active:
            raise AdwinRelayInterlockError("Arm Raw relay test first.")
        if bit is not None and (type(bit) is not int or not 0 <= bit < 6 or type(high) is not bool):
            raise ValueError("Select a bit in 0..5 and a HIGH or LOW output.")
        self.check_file()
        off = rows.off_word(self.controller.board.output_wiring)
        word = off if bit is None else (off & ~(1 << bit)) | (int(high) << bit)
        self.readbacks.clear()

        def observe(command, actual):
            self.readbacks.append((command, actual))
            self.observe(dict(commanded=command, readback=actual))

        def drive():
            return self.controller._test_relay_setup_word(off, word, previous=self.previous, observe=observe)

        self.write(dict(action="raw_relay_test", bit=bit, high=high, safe_off_word=off, physical_word=word,
                        logical_mask=word ^ off, drive_mode="limited", drive_limit_v=self.cap), drive)
        self.previous = (off, word)

    def commit(self, wiring, name):
        if not self.active or self.armed or not name.strip():
            raise AdwinError("An active setup session and operator name are required.")
        self.check_file()
        self.confirmed = wiring.confirmed_in_tester(name)
        self.observe(dict(confirmed_wiring=self.confirmed.to_dict()))
        self.close()

    def close(self, *args):
        self.armed = False
        super().close(*args)


class RelayWiringSetup(QtWidgets.QDialog):
    def __init__(self, controller, wiring, drive_cap, parent=None, *, log=None):
        super().__init__(parent)
        self.setWindowTitle("Relay Wiring Setup")
        self._controller = controller
        self._manual = RelayTestSession(controller, drive_cap)
        self._current = wiring
        self._proposal = None
        self._cap = drive_cap
        self._worker = None
        self._cancel_requested = False
        self.outputs_verified_off = False
        self._log = log
        self._direct = False
        self._roles = []
        self._body = QtWidgets.QVBoxLayout()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self._body)
        self._error = QtWidgets.QLabel()
        self._error.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._error.setWordWrap(True)
        layout.addWidget(self._error)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
        self._prerequisites()

    def _page(self, text):
        while self._body.count():
            item = self._body.takeAt(0)
            item.widget().hide()
            item.widget().deleteLater()
        self._error.clear()
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        self._body.addWidget(label)

    def _button(self, text, action):
        button = QtWidgets.QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        self._body.addWidget(button)
        return button

    def _prerequisites(self):
        self._page(f"Limited drive · {self._cap:g} V. Stop sine output and zero both DACs. "
                   "Keep amplifier drive and the pulse supply off throughout setup.")
        self._attest = QtWidgets.QCheckBox("Amplifier drive is off and pulse/IRM supply is off or disconnected")
        self._body.addWidget(self._attest)
        bar = QtWidgets.QWidget()
        strip = QtWidgets.QHBoxLayout(bar)
        strip.setContentsMargins(0, 0, 0, 0)
        self._arm = QtWidgets.QCheckBox("Raw relay test")
        self._arm.toggled.connect(self._arm_changed)
        strip.addWidget(self._arm)
        self._status = QtWidgets.QLabel()
        strip.addWidget(self._status)
        strip.addStretch()
        self._release = QtWidgets.QPushButton("All released")
        self._release.setObjectName("safetyRecover")
        self._release.setAutoDefault(False)
        self._release.clicked.connect(lambda: self._raw())
        strip.addWidget(self._release)
        self._body.addWidget(bar)
        self._readout = QtWidgets.QLabel("Commanded and read-back words appear here after a raw write.")
        self._readout.setWordWrap(True)
        self._body.addWidget(self._readout)
        self._initial = self._current or RelayWiring()
        table = self._table = RelayRoleTable(self._initial.roles, self, active_low=self._initial.active_low)
        table.setAccessibleName("Relay wiring and physical output tests")
        table.setColumnCount(6)
        table.setHorizontalHeaderLabels(["Output", "Role", "Observed relay", "Raw output", "Logical state", "Safe-off bit"])
        table.horizontalHeader().setStretchLastSection(False)
        table.setAlternatingRowColors(True)
        self._raw_buttons = {}
        self._last_word = None
        self._edited = set()
        for bit in range(6):
            level = table.cellWidget(bit, 2)
            level.setItemText(0, "Engaged (up/connected) when HIGH")
            level.setItemText(1, "Engaged when LOW")
            level.addItem("Not checked", None)
            if self._initial.roles[bit] in {"unused", "unknown"}:
                level.setCurrentIndex(2)
            level.setEnabled(True)
            level.currentIndexChanged.connect(lambda _, b=bit: self._observed(b))
            table.cellWidget(bit, 1).currentIndexChanged.connect(lambda _, b=bit: self._role_changed(b))
            pair = QtWidgets.QWidget()
            buttons = QtWidgets.QHBoxLayout(pair)
            buttons.setContentsMargins(2, 1, 2, 1)
            buttons.setSpacing(3)
            for high, label in enumerate(("LOW", "HIGH")):
                button = QtWidgets.QPushButton(label)
                button.setAccessibleName(f"Drive bit {bit} {label}")
                button.setObjectName("relayToggle")
                button.setAutoDefault(False)
                button.setCheckable(True)
                button.clicked.connect(lambda _, b=bit, h=bool(high): self._raw(b, h))
                buttons.addWidget(button)
                self._raw_buttons[bit, bool(high)] = button
            table.setCellWidget(bit, 3, pair)
            for column in (4, 5):
                table.setItem(bit, column, QtWidgets.QTableWidgetItem("Not checked"))
        table.resizeColumnsToContents()
        table.resizeRowsToContents()
        table.setMinimumWidth(520)
        table.setMinimumHeight(table.horizontalHeader().height() + table.verticalHeader().length() + 22)
        self.resize(min(table.horizontalHeader().length() + 48, int(self.screen().availableGeometry().width() * .94)), 620)
        self._body.addWidget(table)
        self._preview = QtWidgets.QLabel()
        self._preview.setWordWrap(True)
        self._body.addWidget(self._preview)
        self._save = self._button("Save", self._review_raw)
        self._guided = [self._button("Identify each output", lambda: self._start(False))]
        if self._current is not None:
            self._guided.append(self._button("Confirm current wiring", lambda: self._start(True)))
        self._attest.toggled.connect(self._refresh)
        self._refresh()

    def _observed(self, bit):
        self._edited.add(bit)
        self._refresh()

    def _role_changed(self, bit):
        level = self._table.cellWidget(bit, 2)
        level.setEnabled(True)
        if self._table.cellWidget(bit, 1).currentData() == "unused":
            level.setCurrentIndex(2)
        elif not self._manual.armed and level.currentData() is None and bit not in self._edited:
            # Preserve the proposed HIGH default in the original guided flow.
            with QtCore.QSignalBlocker(level):
                level.setCurrentIndex(0)
        self._refresh()

    def _rows(self):
        return RelayRows(self._table.roles(), tuple(self._table.cellWidget(b, 2).currentData() for b in range(6)))

    def _refresh(self):
        armed = self._manual.armed
        rows = self._rows()
        off = rows.off_word(self._initial)
        self._attest.setEnabled(not armed)
        self._arm.setEnabled(self._attest.isChecked())
        self._release.setEnabled(armed)
        self._save.setEnabled(armed)
        for button in self._guided:
            button.setEnabled(self._attest.isChecked() and not armed)
        set_status_chip(self._status, "Armed" if armed else "Disarmed", "warning" if armed else "neutral")
        for bit, low in enumerate(rows.observed_low):
            high = None if self._last_word is None else bool(self._last_word & (1 << bit))
            for value in (False, True):
                button = self._raw_buttons[bit, value]
                button.setEnabled(armed)
                button.setChecked(high is value)
            state = "Not checked" if low is None else "Unknown"
            if high is not None and low is not None:
                state = "Engaged" if high != low else "Released"
            self._table.item(bit, 4).setText(state)
            self._table.item(bit, 5).setText("HIGH · 1" if off & (1 << bit) else "LOW · 0")
        try:
            wiring = rows.proposal()
            irm = str(wiring.irm_word) if wiring.irm_mask else "none"
            detail = f"Axial {wiring.axial_word}   ·   Transverse {wiring.transverse_word}   ·   IRM {irm}"
        except ValueError as exc:
            detail = str(exc)
        self._preview.setText(f"Safe-off {off} (0b{off:06b})   ·   {detail}")

    def _arm_changed(self, checked):
        attested = self._attest.isChecked()

        def ready():
            self._last_word = self._manual.previous[1] if checked else None
            if checked and not self._initial.confirmed:
                for bit in set(range(6)) - self._edited:
                    self._table.cellWidget(bit, 2).setCurrentIndex(2)
            self._readout.setText("Watch each relay while switching LOW and HIGH. Unchecked bits keep their saved off level."
                                  if checked else "Saved off word verified.")
            self._enable_panel()

        if checked:
            self.outputs_verified_off = False
            self._run(lambda: self._manual.start(amplifier_off=attested, pulse_off=attested), ready)
        else:
            self._run(self._verify_off, ready)

    def _enable_panel(self):
        for index in range(self._body.count()):
            self._body.itemAt(index).widget().setEnabled(True)
        self._refresh()

    def _raw(self, bit=None, high=None, *, review=None):
        rows = self._rows()
        self._refresh()

        def settled():
            self._last_word = self._manual.previous[1]
            self._readout.setText("   ·   ".join(
                f"Commanded {cmd} (0b{cmd:06b})   Read back {actual} (0b{actual:06b})"
                for cmd, actual in self._manual.readbacks))
            if review is None:
                self._enable_panel()
            else:
                self._manual.armed = False
                self._confirmation(review)

        self._run(lambda: self._manual.raw(rows, bit, high), settled)

    def _review_raw(self):
        try:
            wiring = self._rows().proposal()
        except ValueError as exc:
            self._error.setText(str(exc))
            return
        self._direct = True
        self._raw(review=wiring)

    def _write(self, action, operation, **details):
        self._manual.check_file()
        return self._manual.write(dict(action=action, drive_mode="limited", drive_limit_v=self._cap, **details),
                                  operation)

    def _word(self, logical):
        wiring = self._proposal
        word = wiring.physical_word(logical)
        return self._write("wiring_setup_relay_word",
                           lambda: self._controller.test_relay_setup_bit(wiring, logical),
                           word=word, **wiring.evidence(word))

    def _start(self, quick):
        try:
            self._proposal = self._rows().proposal()
        except ValueError as exc:
            self._error.setText(str(exc))
            return

        attested = self._attest.isChecked()
        self.outputs_verified_off = False

        def initialize():
            self._manual.start(amplifier_off=attested, pulse_off=attested, proposal=self._proposal)

        self._run(initialize, lambda: self._confirmation(self._proposal) if quick else self._identify())

    def _identify(self):
        self._roles = []
        self._bit_page()

    def _bit_page(self):
        bit = len(self._roles)
        if bit == 6:
            self._review()
            return
        self._page(f"Output {bit + 1} of 6. Watch the relay box as bit {bit} switches on by itself.")
        self._button(f"Switch on bit {bit} alone", lambda: self._run(lambda: self._word(1 << bit),
                                                                   lambda: self._observe(bit)))

    def _observe(self, bit):
        self._page(f"Bit {bit} is on. What happened at the relay box?")
        choices = QtWidgets.QComboBox()
        choices.addItem("Choose what happened", None)
        for role, label in ROLE_LABELS.items():
            choices.addItem({"axial": "Axial AF relay", "transverse": "Transverse AF relay",
                             "unused": "Nothing"}.get(role, label), role)
        self._body.addWidget(choices)

        def record():
            self._roles.append(choices.currentData())
            self._bit_page()

        next_button = self._button("Switch off and continue", lambda: self._run(lambda: self._word(0), record))
        next_button.setEnabled(False)
        choices.currentIndexChanged.connect(lambda index: next_button.setEnabled(index != 0))

    def _review(self):
        self._page("Review the roles observed at the relay box.")
        table = RelayRoleTable(self._roles, self, active_low=self._proposal.active_low)
        table.setEnabled(False)
        self._body.addWidget(table)
        try:
            unknown = ", ".join(str(bit) for bit, role in enumerate(self._roles) if role == "unknown")
            if unknown:
                raise ValueError(f"Re-test the unknown relay outputs (bits {unknown}) before confirming wiring.")
            proposal = RelayWiring(table.roles(), active_low=self._proposal.active_low)
        except ValueError as exc:
            self._error.setText(str(exc))
        else:
            self._body.addWidget(QtWidgets.QLabel(wiring_words(proposal)))
            self._button("Verify axial and transverse at the relay box", lambda: self._confirmation(proposal))
        self._button("Identify outputs again", self._identify)

    def _confirmation(self, wiring):
        self._proposal = wiring
        self._page("Keep amplifier drive off. Verify the roles at the relay box.")
        table = RelayRoleTable(wiring.roles, self, active_low=wiring.active_low)
        table.setEnabled(False)
        self._body.addWidget(table)
        self._body.addWidget(QtWidgets.QLabel(wiring_words(wiring)))
        try:
            wiring.require_known_roles()
        except ValueError as exc:
            self._error.setText(str(exc))
            self._button("Identify outputs again", self._identify)
            return
        name = QtWidgets.QLineEdit()
        name.setPlaceholderText("Operator name (required)")
        if not self._direct:
            name.setText(getpass.getuser())
        self._body.addWidget(name)
        select = self._button("Select Axial AF", lambda: self._select(wiring, "axial", name.text()))
        select.setEnabled(bool(name.text().strip()))
        name.textChanged.connect(lambda text: select.setEnabled(bool(text.strip())))

    def _select(self, wiring, coil, name):
        def select():
            self._write("wiring_setup_select_coil", lambda: self._controller.confirm_relay_wiring_selection(wiring, coil),
                        coil=coil, wiring=wiring.to_dict(), **wiring.evidence(getattr(wiring, coil + "_word")))

        def ask():
            self._page(f"Does the relay box show ONLY the {coil} coil connected?")
            self._button("Yes", lambda: self._yes(wiring, coil, name))
            self._button("No", lambda: self._run(lambda: self._word(0), self._identify))

        self._run(select, ask)

    def _yes(self, wiring, coil, name):
        if coil == "axial":
            self._page("Axial confirmed. Verify the transverse coil next.")
            self._button("Select Transverse AF", lambda: self._select(wiring, "transverse", name))
            return
        checks = tuple((bit, role) for bit, role in enumerate(wiring.roles) if role in {"irm", "unused"})
        self._run(lambda: self._word(0), lambda: self._verify_released(wiring, name, checks))

    def _verify_released(self, wiring, name, checks):
        # Coil selection can look right with the wrong polarity, because both coil
        # lines simply trade places. Only the off word tells the two apart.
        self._page("All relays are now switched off. Is every coil disconnected at the relay box?")
        self._button("Yes, all disconnected", lambda: self._verify_individual_outputs(wiring, name, checks))
        self._button("No, something is still connected", lambda: self._run(self._verify_off, self._wrong_polarity))

    def _wrong_polarity(self):
        self._prerequisites()
        self._error.setText("The off signal leaves relays connected, so nothing was saved. Those relays connect when "
                            "their signal is LOW. Use Raw relay test to find each one, set it to Engaged when LOW, "
                            "check its role, then save.")

    def _verify_individual_outputs(self, wiring, name, remaining):
        if not remaining:
            self._save_confirmed(wiring, name)
            return
        (bit, role), *rest = remaining
        is_irm = role == "irm"
        label = "IRM" if is_irm else role
        self._page(f"Verify {label} bit {bit} with all other outputs off.")

        def ask():
            question = ("Did ONLY the IRM relay switch (no AF coil relay)?" if is_irm
                        else "Did any coil relay or LED change?")
            self._page(f"Bit {bit} is on by itself. {question}")
            def advance():
                self._run(lambda: self._word(0), lambda: self._verify_individual_outputs(wiring, name, rest))

            def identify_again():
                self._run(lambda: self._word(0), self._identify)

            self._button("Yes", advance if is_irm else identify_again)
            self._button("No", identify_again if is_irm else advance)

        self._button(f"Test {label} bit {bit}", lambda: self._run(lambda: self._word(1 << bit), ask))

    def _save_confirmed(self, wiring, name):
        def finish():
            self.outputs_verified_off = True
            super(RelayWiringSetup, self).done(QtWidgets.QDialog.DialogCode.Accepted)

        self._run(lambda: self._manual.commit(wiring, name), finish)

    def _verify_off(self):
        self.outputs_verified_off = False
        if self._manual.active:
            self._manual.close()
        else:
            recover_af_diagnostic(self._controller, store=self._manual.store)
        self.outputs_verified_off = True

    def _run(self, action, success, failure=None):
        if self._worker is not None:
            return
        self._error.setText("Waiting for ADwin readback...")
        for index in range(self._body.count()):
            self._body.itemAt(index).widget().setEnabled(False)
        self._worker = _RelayStep(action, self)
        self._worker.finished.connect(self._settled)
        self._success = success
        self._failure = failure
        self._worker.start()

    @QtCore.Slot()
    def _settled(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        if self._cancel_requested and not self._manual.saved:
            self.reject()
        elif worker.error is None:
            self._error.clear()
            self._success()
        elif self._failure is not None:
            self._failure(worker.error)
        else:
            self._page("Relay wiring setup stopped. Cancel to verify outputs off.")
            error = str(worker.error)
            for command, actual in self._manual.readbacks:
                if actual != command and "mismatch" not in error:
                    error = f"Relay mismatch. Commanded {command}, read back {actual}. {error}"
            self._error.setText(error)

    def done(self, result):
        # Direct done()/accept() must not bypass a pending relay step.
        self.reject()

    def _dismiss(self):
        super().done(QtWidgets.QDialog.DialogCode.Rejected)

    def reject(self):
        if self._worker is not None:
            if self._failure is None:
                self._cancel_requested = True
                self._manual.cancelled.set()
            return
        self._cancel_requested = False
        self._run(self._verify_off, self._dismiss, self._offer_close_unverified)

    def _offer_close_unverified(self, error):
        self._page("The tester could not verify that the ADwin outputs are off.")
        self._error.setText(str(error))
        self._button("Retry", self.reject)
        self._button("Close anyway (outputs NOT verified)", lambda: self._close_unverified(error))

    def _close_unverified(self, error):
        if self._log is not None:
            self._log(f"Relay Wiring Setup closed with outputs NOT verified: {error}")
        self._dismiss()

    def closeEvent(self, event):
        event.ignore()
        self.reject()
