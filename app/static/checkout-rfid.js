'use strict';

// Checkout needs a registered RFID card. Intercept the submit and show a reminder dialog.
(() => {
    const dialog = document.querySelector('[data-rfid-required]');
    if (!dialog) return;
    const form = document.querySelector('form.checkout-summary');
    const submitButton = form?.querySelector('button[type="submit"]');
    const closeButton = dialog.querySelector('[data-rfid-required-close]');
    const registerLink = dialog.querySelector('a.button');
    let trigger = null;
    let releaseFocus = null;

    function open(source) {
        trigger = source || null;
        dialog.hidden = false;
        // Modal dialog: move focus inside, trap Tab there and inert the page behind.
        releaseFocus = window.containDialogFocus
            ? window.containDialogFocus(dialog, registerLink)
            : (registerLink?.focus(), null);
    }

    function close() {
        dialog.hidden = true;
        releaseFocus?.();
        releaseFocus = null;
        trigger?.focus();
    }

    // Clicking Submit must show the reminder straight away, before the browser's own
    // field validation runs (an invalid form never fires a submit event).
    submitButton?.addEventListener('click', event => {
        if (submitButton.disabled) return;
        event.preventDefault();
        open(submitButton);
    });

    document.addEventListener('submit', event => {
        const target = event.target;
        if (!(target instanceof HTMLFormElement) || !target.matches('form.checkout-summary')) return;
        event.preventDefault();
        open(target.querySelector('button[type="submit"]'));
    }, true);

    closeButton?.addEventListener('click', close);
    dialog.addEventListener('click', event => {
        if (event.target === dialog) close();
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !dialog.hidden) close();
    });
})();
