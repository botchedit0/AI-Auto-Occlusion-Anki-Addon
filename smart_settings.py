"""Account and provider controls hosted in Anki's settings dialog."""
from threading import Event

from aqt import mw
from aqt.qt import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QPushButton, QSpinBox
from aqt.utils import showInfo, showWarning

from .smart_analysis import (DEFAULT_AI_PAGE_RETRIES, DEFAULT_MCQ_MASKS, MAX_AI_PAGE_RETRIES,
                             MAX_BATCH_PAGES, MCQ_REGIONS, configured_batch_pages, configured_page_retries)
from .smart_inference import models
from .smart_session import Store, sign_in, sign_out


def settings():
    config = dict(mw.addonManager.getConfig(__name__) or {})
    # Upgrade old installations without ever routing the live editor to a fixture.
    if config.get("smart_provider") == "mock":
        config["smart_provider"] = "chatgpt"
    return config


def show_settings(editor, cancel_account):
    config = settings()
    store = Store(mw.pm.base)
    dialog = QDialog(editor.widget)
    dialog.setWindowTitle("Smart Occlusion settings")
    form = QFormLayout(dialog)
    provider, accounts, model = (QComboBox(dialog) for _ in range(3))
    provider.addItem("ChatGPT plan", "chatgpt")
    provider.addItem("Local Ollama", "ollama")
    provider.setCurrentIndex(max(0, provider.findData(config.get("smart_provider"))))
    form.addRow("Provider", provider)
    form.addRow("Account", accounts)
    login = QPushButton("Continue with ChatGPT")
    logout = QPushButton("Sign out")
    refresh = QPushButton("Discover vision models")
    status = QLabel()
    status.setWordWrap(True)
    usage = QLabel('<a href="https://chatgpt.com/settings/usage">Manage plan usage and credit access</a>')
    usage.setOpenExternalLinks(True)
    form.addRow(login, logout)
    form.addRow("Connection", status)
    form.addRow(usage)
    form.addRow("Vision model", model)
    form.addRow(refresh)
    colors = QComboBox(dialog)
    colors.addItem("Different color for each card", True)
    colors.addItem("Single yellow color", False)
    colors.setCurrentIndex(0 if config.get("smart_group_colors", True) else 1)
    form.addRow("Preview mask colors", colors)
    corrections = QCheckBox("Auto-select all corrections")
    corrections.setChecked(config.get("smart_auto_corrections", False))
    pearls = QCheckBox("Auto-select all study pearls")
    pearls.setChecked(config.get("smart_auto_pearls", False))
    form.addRow("Back Extra", corrections)
    form.addRow(pearls)
    mcq_masks = QComboBox(dialog)
    for mask in range(DEFAULT_MCQ_MASKS, -1, -1):
        hidden = [name for index, name in enumerate(MCQ_REGIONS) if mask & (1 << index)]
        mcq_masks.addItem("Hide " + " + ".join(hidden) if hidden else "Show all answer regions", mask)
    mcq_masks.setToolTip("The vignette and question always stay visible. Regions not listed stay visible.")
    selected = mcq_masks.findData(config.get("smart_mcq_masks", DEFAULT_MCQ_MASKS))
    mcq_masks.setCurrentIndex(max(0, selected))
    form.addRow("Multiple Choice AI settings", mcq_masks)
    batch_pages = QSpinBox(dialog)
    batch_pages.setRange(0, MAX_BATCH_PAGES)
    batch_pages.setSpecialValueText("Auto (all included pages)")
    batch_pages.setValue(configured_batch_pages(config))
    batch_help = QLabel("Auto processes every included study page. Each page uses a separate AI request. "
                        "Set a smaller batch to review results sooner or shorten each run.")
    batch_help.setWordWrap(True)
    batch_pages.setToolTip(batch_help.text())
    form.addRow("AI pages per batch", batch_pages)
    form.addRow(batch_help)
    retries = QSpinBox(dialog)
    retries.setRange(0, MAX_AI_PAGE_RETRIES)
    retries.setSpecialValueText("Off")
    retries.setValue(configured_page_retries(config))
    retries.setToolTip("Retries after the initial attempt on a failed PDF page. More retries can take longer and use plan usage.")
    form.addRow("AI retries per page", retries)
    instructions = QPlainTextEdit()
    instructions.setPlainText(config.get("smart_instructions", ""))
    form.addRow("Study preferences", instructions)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    form.addRow(buttons)
    stop = Event()
    labels = {}
    credential_error = ""

    def selection():
        chat = provider.currentData() == "chatgpt"
        connected = labels.get(accounts.currentData(), ("", False))[1]
        for widget in (accounts, login, logout, usage):
            widget.setVisible(chat)
        logout.setEnabled(connected)
        model.clear()
        saved_model = config.get("smart_model")
        if (saved_model and provider.currentData() == config.get("smart_provider", "chatgpt")
                and (not chat or accounts.currentData() == config.get("smart_account"))):
            model.addItem(saved_model, saved_model)
        refresh.setEnabled(connected or not chat)
        status.setText((credential_error or ("Connected" if connected else "Sign in to use your ChatGPT plan")) if chat
                       else "Discover installed models on 127.0.0.1:11434")

    def reload_accounts(selected):
        nonlocal labels, credential_error
        try:
            labels = store.labels()
        except (ValueError, OSError) as error:
            labels = {}
            credential_error = str(error)
        else:
            credential_error = ""
        accounts.blockSignals(True)
        accounts.clear()
        accounts.addItem("Add an account…", "")
        for client, (label, _) in labels.items():
            accounts.addItem(label, client)
        accounts.setCurrentIndex(max(0, accounts.findData(selected)))
        accounts.blockSignals(False)
        selection()

    def run(task, result, message):
        for control in (provider, accounts, login, logout, refresh, buttons.button(QDialogButtonBox.StandardButton.Save)):
            control.setEnabled(False)
        status.setText(message)

        def done(future):
            if stop.is_set():
                return
            for control in (provider, accounts, login, logout, refresh, buttons.button(QDialogButtonBox.StandardButton.Save)):
                control.setEnabled(True)
            try:
                value = future.result()
            except Exception as error:
                selection()
                status.setText(str(error) if isinstance(error, ValueError) else "Connection failed. Try reconnecting.")
            else:
                result(value)

        mw.taskman.run_in_background(task, done, uses_collection=False)

    def discover():
        p, client = provider.currentData(), accounts.currentData()

        def populate(rows):
            model.clear()
            for slug, label in rows:
                model.addItem(label, slug)
            if rows:
                model.setCurrentIndex(max(0, model.findData(config.get("smart_model"))))
            status.setText("Connected" if rows else "No compatible vision models available.")
            logout.setEnabled(p == "chatgpt" and labels.get(client, ("", False))[1])

        run(lambda: models(p, store, client), populate, "Looking up vision models…")

    def connect():
        selected = accounts.currentData()

        def signed(client):
            reload_accounts(client)
            latest = settings()
            welcomed = latest.get("smart_welcomed", [])
            if client not in welcomed:
                showInfo("You’re using your ChatGPT plan. Manage this app’s plan and credit access "
                         "in ChatGPT Settings → Usage.", parent=dialog)
                latest["smart_welcomed"] = [*welcomed, client]
                mw.addonManager.writeConfig(__name__, latest)
            discover()

        run(lambda: sign_in(store, selected, stop), signed, "Finish authorization in your system browser…")

    def disconnect():
        selected = accounts.currentData()
        cancel_account(selected)

        def revoke():
            try:
                return sign_out(store, selected)
            except Exception:
                return False

        def signed_out(ok):
            reload_accounts(selected)
            if credential_error or labels.get(selected, ("", False))[1]:
                status.setText("Could not verify local sign-out. Check the credential store and disconnect in ChatGPT Settings.")
            else:
                status.setText("Signed out." if ok else "Local session cleared. Check remote access in ChatGPT Settings.")

        run(revoke, signed_out, "Signing out…")

    def save():
        text = instructions.toPlainText()
        preferences = dict(smart_group_colors=colors.currentData(),
                           smart_auto_corrections=corrections.isChecked(),
                           smart_auto_pearls=pearls.isChecked(),
                           smart_mcq_masks=mcq_masks.currentData(),
                           smart_batch_pages=batch_pages.value(), smart_page_retries=retries.value())
        defaults = dict(smart_group_colors=True, smart_mcq_masks=DEFAULT_MCQ_MASKS, smart_batch_pages=0,
                        smart_page_retries=DEFAULT_AI_PAGE_RETRIES)
        if (not model.currentData()
                and any(value != config.get(key, defaults.get(key, False)) for key, value in preferences.items())
                and provider.currentData() == config.get("smart_provider", "chatgpt")
                and (accounts.currentData() or "") == (config.get("smart_account") or "")
                and text == config.get("smart_instructions", "")):
            latest = settings()
            latest.update(preferences)
            mw.addonManager.writeConfig(__name__, latest)
            dialog.accept()
            return
        if len(text) > 4000 or not model.currentData():
            showWarning("Choose a discovered vision model and use at most 4,000 characters of instructions.", parent=dialog)
            return
        latest = settings()
        latest.update(preferences)
        latest.update(smart_provider=provider.currentData(), smart_model=model.currentData(),
                      smart_account=accounts.currentData(), smart_instructions=text)
        mw.addonManager.writeConfig(__name__, latest)
        dialog.accept()

    accounts.currentIndexChanged.connect(selection)
    provider.currentIndexChanged.connect(selection)
    login.clicked.connect(connect)
    logout.clicked.connect(disconnect)
    refresh.clicked.connect(discover)
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    dialog.finished.connect(lambda _: stop.set())
    reload_accounts(config.get("smart_account"))
    dialog.resize(510, 350)
    dialog.exec()
