"""Guided station relay identification and live confirmation."""
from PySide6 import QtCore, QtWidgets

from rapidpy_common.adwin_af import AdwinError
from rapidpy_common.af_diagnostic_safety import ManualAdwinDiagnostic, recover_af_diagnostic
from rapidpy_common.af_relay_widget import RelayRoleTable, wiring_words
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


class RelayWiringSetup(QtWidgets.QDialog):
    def __init__(self, controller, wiring, drive_cap, parent=None, *, log=None):
        super().__init__(parent)
        self.setWindowTitle("Relay Wiring Setup")
        self._controller = controller
        self._manual = ManualAdwinDiagnostic(controller)
        self._current = wiring
        self._proposal = None
        self._cap = drive_cap
        self._worker = None
        self._cancel_requested = False
        self.outputs_verified_off = False
        self._log = log
        self._initial_file = _station_file()
        self._roles = []
        self._body = QtWidgets.QVBoxLayout()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self._body)
        self._error = QtWidgets.QLabel()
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
        button.clicked.connect(action)
        self._body.addWidget(button)
        return button

    def _prerequisites(self):
        self._page(f"Board ready. Limited drive cap is {self._cap:g} V.\n"
                   "Stop sine output and set both DACs to 0 V. The tester will verify outputs off. "
                   "Keep amplifier drive disabled throughout setup.")
        initial = self._current or RelayWiring()
        self._table = RelayRoleTable(initial.roles, self, active_low=initial.active_low)
        self._body.addWidget(self._table)
        self._body.addWidget(QtWidgets.QLabel("Set the engagement level before testing any output."))
        amplifier_off = QtWidgets.QCheckBox("I have switched amplifier drive off")
        self._body.addWidget(amplifier_off)
        start = self._button("Identify each output", lambda: self._start(False))
        start.setEnabled(False)
        amplifier_off.toggled.connect(start.setEnabled)
        if self._current is not None:
            quick = self._button("Confirm current wiring", lambda: self._start(True))
            quick.setEnabled(False)
            amplifier_off.toggled.connect(quick.setEnabled)

    def _write(self, action, operation, **details):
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
            self._proposal = RelayWiring(self._table.roles(), active_low=self._table.active_low())
        except ValueError as exc:
            self._error.setText(str(exc))
            return

        def initialize():
            self._controller.verify_relay_setup_ready(require_zero=False)

            def verify():
                self._controller.verify_relay_setup_ready()
                if _station_file() != self._initial_file:
                    raise AdwinError("Station wiring changed. Start Relay Wiring Setup again.")
                word = self._controller.get_digout()
                if word != self._proposal.safe_off_word:
                    raise AdwinError("All relays must read off before setup.")
                return self._proposal.evidence(word)

            self._write("wiring_setup_preflight", verify, amplifier_drive_off_attested=True,
                        wiring=self._proposal.to_dict())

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
        name.setPlaceholderText("Operator name (optional)")
        self._body.addWidget(name)
        self._button("Select Axial AF", lambda: self._select(wiring, "axial", name.text()))

    def _select(self, wiring, coil, name):
        def select():
            if _station_file() != self._initial_file:
                raise AdwinError("Station wiring changed. Start Relay Wiring Setup again.")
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
        self._run(lambda: self._word(0), lambda: self._verify_individual_outputs(wiring, name, checks))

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
            try:
                with self._manual.store.operation_lease():
                    if self._manual.store.pending() is not None or _station_file() != self._initial_file:
                        raise AdwinError("Station wiring or hardware ownership changed. Start Relay Wiring Setup again.")
                    save_relay_wiring(wiring.confirmed_in_tester(name))
            except (OSError, RuntimeError, ValueError) as exc:
                self._page("Station relay wiring could not be saved.")
                self._error.setText(str(exc))
                return
            super(RelayWiringSetup, self).done(QtWidgets.QDialog.DialogCode.Accepted)

        self._run(self._verify_off, finish)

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
        if self._cancel_requested:
            self.reject()
        elif worker.error is None:
            self._error.clear()
            self._success()
        elif self._failure is not None:
            self._failure(worker.error)
        else:
            self._page("Relay wiring setup stopped. Cancel to verify outputs off.")
            self._error.setText(str(worker.error))

    def done(self, result):
        # Direct done()/accept() must not bypass a pending relay step.
        self.reject()

    def _dismiss(self):
        super().done(QtWidgets.QDialog.DialogCode.Rejected)

    def reject(self):
        if self._worker is not None:
            if self._failure is None:
                self._cancel_requested = True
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
