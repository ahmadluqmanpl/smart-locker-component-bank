'use strict';

// Staff "link your RFID card" dialog shown after login: tap flow, no UID typing.
(() => {
    const panel = document.querySelector('[data-staff-rfid]');
    if (!panel) return;
    const message = panel.querySelector('[data-staff-rfid-message]');
    const countdown = panel.querySelector('[data-staff-rfid-countdown]');
    const start = panel.querySelector('[data-staff-rfid-start]');
    const cancel = panel.querySelector('[data-staff-rfid-cancel]');
    const csrf = document.querySelector('meta[name="csrf-token"]').content;

    // The prompt is modal: move focus into it and keep Tab inside it while open.
    if (window.containDialogFocus) window.containDialogFocus(panel);

    let session = null;
    let deadline = 0;
    let busy = false;

    function text(element, value) {
        if (element.textContent !== value) element.textContent = value;
    }

    function active() {
        return !!session && session.status === 'pending';
    }

    function paint() {
        start.hidden = active();
        cancel.hidden = !active();
        start.disabled = busy;
        cancel.disabled = busy;
        countdown.hidden = !active();
        if (active()) {
            const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
            text(countdown, seconds > 0
                ? `${seconds} s — tap your card on the reader now.`
                : 'Checking whether the window has ended…');
        }
    }

    async function call(url, payload) {
        const headers = {Accept: 'application/json', 'X-CSRFToken': csrf};
        if (payload) headers['Content-Type'] = 'application/json';
        const response = await fetch(url, {
            method: 'POST', headers, cache: 'no-store',
            body: payload ? JSON.stringify(payload) : undefined,
        });
        return {data: await response.json(), ok: response.ok};
    }

    function apply(data) {
        if (data.registered) {
            location.reload();
            return;
        }
        session = data.session || null;
        const remaining = session && session.remaining_seconds;
        deadline = performance.now() + (Number.isFinite(remaining) ? Math.max(0, remaining) * 1000 : 0);
        if (session && session.status !== 'pending') {
            text(message, session.failure_reason || 'Registration did not complete. Try again or see lab staff.');
        } else if (!busy) {
            text(message, '');
        }
        paint();
    }

    async function refresh() {
        if (busy || document.hidden) return;
        try {
            const {data, ok} = await call(panel.dataset.statusUrl);
            if (ok) apply(data);
        } catch {
            /* keep the previous state; the next tick retries */
        }
    }

    async function begin() {
        if (busy) return;
        busy = true;
        text(message, '');
        paint();
        try {
            const {data, ok} = await call(panel.dataset.startUrl);
            busy = false;
            if (!ok || data.message) {
                text(message, data.message || 'Could not start the registration window. Try again.');
                paint();
                return;
            }
            apply(data);
            if (data.reader_readiness && data.reader_readiness !== 'online') {
                text(message, 'The locker reader is not ready right now. Try again shortly.');
            }
        } catch {
            busy = false;
            text(message, 'Could not reach the server. Try again.');
            paint();
        }
    }

    async function cancelFlow() {
        if (busy || !active()) return;
        busy = true;
        paint();
        try {
            const {data, ok} = await call(panel.dataset.cancelUrl, {session_id: session.id});
            busy = false;
            if (ok) apply(data);
        } catch {
            busy = false;
            paint();
        }
    }

    start.addEventListener('click', begin);
    cancel.addEventListener('click', cancelFlow);

    setInterval(() => {
        if (document.hidden) return;
        paint();
        if (active()) refresh();
    }, 1000);

    // Pick up a window that is already open (another tab) or report a busy/offline reader.
    (async () => {
        try {
            const {data, ok} = await call(panel.dataset.statusUrl);
            if (!ok) return;
            if (data.session) {
                apply(data);
            } else if (data.reader_readiness !== 'online') {
                text(message, data.reader_readiness === 'offline'
                    ? 'The locker reader is offline. Try again shortly.'
                    : 'The locker reader is busy or unavailable right now. Try again shortly.');
            }
        } catch {
            /* the Start button will report any problem */
        }
    })();
})();
