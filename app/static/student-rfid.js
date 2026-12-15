'use strict';

(() => {
    const panel = document.querySelector('[data-rfid-status-url]');
    if (!panel) return;

    const node = name => panel.querySelector(`[data-rfid-${name}]`);
    const card = node('card-state');
    const locker = node('locker');
    const location = node('location');
    const reader = node('reader');
    const sessionBox = node('session');
    const message = node('message');
    const countdown = node('countdown');
    const stale = node('stale');
    const error = node('error');
    const actions = node('actions');
    const heading = panel.querySelector('#rfid-registration-heading');
    const start = node('start');
    const startHint = node('start-hint');
    const cancel = node('cancel');
    const steps = [...panel.querySelectorAll('[data-rfid-step]')];
    const csrf = document.querySelector('meta[name="csrf-token"]').content;
    const readers = {
        online: ['Online', 'success', 'When you are at the reader with your card, start registration.'],
        offline: ['Offline', 'warning', 'The registration reader is offline. Wait for it to come back online or contact Component Bank staff.'],
        busy: ['Busy', 'warning', 'The registration reader is busy. Wait until it is available before starting.'],
        unavailable: ['Unavailable', '', 'Registration is unavailable at this reader. Try again later or contact Component Bank staff.'],
    };

    let state;
    let deadline = 0;
    let mutation = false;
    let actionVersion = 0;
    let polling = false;
    let pollTimer;
    let isStale = false;

    function text(element, value) {
        if (element.textContent !== value) element.textContent = value;
    }

    function isActive() {
        return !state.registered && state.session?.status === 'pending';
    }

    function updateCountdown() {
        countdown.hidden = !isActive();
        if (countdown.hidden) return;
        const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
        text(countdown, seconds > 0 ? `Time remaining: ${seconds} ${seconds === 1 ? 'second' : 'seconds'}` : 'Checking whether the registration window has ended…');
        if (!seconds && !isStale && !mutation) text(message, 'Stop tapping while we confirm whether registration has ended.');
    }

    function paint() {
        const {registered, locker_id: lockerId, reader_readiness: readiness, session} = state;
        const [readerLabel, readerTone, readerHint] = Object.hasOwn(readers, readiness) ? readers[readiness] : readers.unavailable;
        text(card, registered ? 'Registered' : 'Not registered');
        card.classList.toggle('success', registered);
        text(locker, lockerId || 'Not configured');
        text(location, lockerId ? `locker ${lockerId}` : 'the locker bank');
        text(reader, readerLabel);
        reader.className = ['badge', readerTone].filter(Boolean).join(' ');

        const active = isActive();
        const status = session?.status;
        const currentStep = registered ? '' : active ? '3' : readiness === 'online' && !isStale ? '2' : '1';
        steps.forEach(step => {
            if (step.dataset.rfidStep === currentStep) step.setAttribute('aria-current', 'step');
            else step.removeAttribute('aria-current');
        });
        let hint = readerHint;
        let tone = readerTone;
        if (registered) {
            hint = 'Your card is registered. Use it at the locker bank when a request is ready for pickup.';
            tone = 'success';
        } else if (active) {
            if (mutation) hint = 'Wait for the registration request to finish before tapping your card.';
            else if (isStale) hint = 'Wait for live status to reconnect before tapping your card.';
            else if (deadline <= performance.now()) hint = 'Stop tapping while we confirm whether registration has ended.';
            else if (readiness === 'online') hint = `Tap your card at ${lockerId ? `locker ${lockerId}` : 'the registration reader'} now.`;
            else hint = 'The reader is not ready. Wait before tapping your card, or cancel registration.';
            tone = readiness === 'online' && !isStale ? '' : 'warning';
        } else if (status === 'cancelled') {
            hint = 'Registration cancelled. Start again when the reader is ready.';
            tone = 'warning';
        } else if (status === 'expired') {
            hint = 'The registration window expired. Start again when you are ready to tap your card.';
            tone = 'warning';
        } else if (session) {
            hint = session.failure_reason || 'Registration did not complete. Try again or contact Component Bank staff.';
            tone = 'warning';
        }
        sessionBox.hidden = false;
        sessionBox.dataset.tone = tone;
        text(message, hint);
        text(stale, isStale ? 'Live status is unavailable. Retrying automatically.' : '');

        const focusWouldHide = (document.activeElement === start && (active || registered)) ||
            (document.activeElement === cancel && !active);
        actions.hidden = registered;
        start.hidden = registered || active;
        start.disabled = mutation || isStale || readiness !== 'online' || registered || active;
        startHint.hidden = start.hidden || !start.disabled || mutation;
        cancel.hidden = !active;
        cancel.disabled = mutation || !active;
        if (focusWouldHide) {
            const next = active ? cancel : start;
            (next.hidden || next.disabled ? heading : next).focus();
        }
        updateCountdown();
    }

    function apply(data) {
        state = data;
        const remaining = data.session?.remaining_seconds;
        deadline = performance.now() + (Number.isFinite(remaining) ? Math.max(0, remaining) * 1000 : 0);
        isStale = false;
        paint();
    }

    async function request(url, payload) {
        const headers = {Accept: 'application/json', 'X-CSRFToken': csrf};
        if (payload) headers['Content-Type'] = 'application/json';
        const response = await fetch(url, {
            method: 'POST', headers, body: payload ? JSON.stringify(payload) : undefined,
            cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(8000),
        });
        const data = await response.json();
        if (typeof data?.registered !== 'boolean' || typeof data.reader_readiness !== 'string' ||
            !(data.session === null || (Number.isInteger(data.session?.id) && typeof data.session.status === 'string'))) {
            throw new Error('Invalid enrollment status');
        }
        return {data, ok: response.ok};
    }

    function schedule() {
        clearTimeout(pollTimer);
        if (!document.hidden) pollTimer = setTimeout(refresh, isActive() ? 1000 : 5000);
    }

    async function refresh() {
        if (document.hidden || polling || mutation) return;
        polling = true;
        const version = actionVersion;
        try {
            const {data, ok} = await request(panel.dataset.rfidStatusUrl);
            if (version !== actionVersion) return;
            if (!ok) throw new Error('Status request failed');
            apply(data);
        } catch {
            if (version === actionVersion) {
                isStale = true;
                paint();
            }
        } finally {
            polling = false;
            schedule();
            maybeAutostart();
        }
    }

    async function act(action) {
        if (mutation || (action === 'start' ? start.disabled : cancel.disabled)) return;
        const control = action === 'start' ? start : cancel;
        const restoreFocus = document.activeElement === control;
        mutation = true;
        actionVersion += 1;
        text(error, '');
        paint();
        try {
            const {data, ok} = action === 'start'
                ? await request(panel.dataset.rfidStartUrl)
                : await request(panel.dataset.rfidCancelUrl, {session_id: state.session.id});
            apply(data);
            if (!ok || data.message) text(error, data.message || 'The request was not accepted. Check the registration status and try again.');
        } catch {
            isStale = true;
            text(error, 'Could not confirm the request. Check the updated registration status before trying again.');
        } finally {
            mutation = false;
            paint();
            if (restoreFocus && document.activeElement === document.body) {
                const next = isActive() ? cancel : start;
                (next.hidden || next.disabled ? heading : next).focus();
            }
            refresh();
        }
    }

    start.addEventListener('click', () => act('start'));
    cancel.addEventListener('click', () => act('cancel'));
    let autostart = panel.dataset.rfidAutostart === '1';
    function maybeAutostart() {
        if (!autostart || start.hidden || start.disabled || isActive()) return;
        autostart = false;
        act('start');
    }
    apply(JSON.parse(node('initial').textContent));
    maybeAutostart();
    setInterval(() => { if (!document.hidden) updateCountdown(); }, 250);
    document.addEventListener('visibilitychange', () => {
        clearTimeout(pollTimer);
        if (!document.hidden) {
            updateCountdown();
            refresh();
        }
    });
    refresh();
})();
