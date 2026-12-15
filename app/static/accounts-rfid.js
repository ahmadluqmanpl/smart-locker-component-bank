'use strict';

// Accounts page: link or replace an account's card by tapping it at the reader.
(() => {
    const rows = document.querySelectorAll('[data-rfid-row]');
    if (!rows.length) return;
    const csrf = document.querySelector('meta[name="csrf-token"]').content;

    rows.forEach(row => {
        const start = row.querySelector('[data-rfid-start]');
        const cancel = row.querySelector('[data-rfid-cancel]');
        const hint = row.querySelector('[data-rfid-hint]');
        let session = null;
        let deadline = 0;
        let busy = false;

        const setHint = value => { if (hint.textContent !== value) hint.textContent = value; };
        const phase = () => !!session && session.status === 'pending';

        function paint() {
            start.hidden = phase();
            cancel.hidden = !phase();
            start.disabled = busy;
            cancel.disabled = busy;
            if (phase()) {
                const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
                setHint(seconds > 0
                    ? `Tap the card at the reader now — ${seconds} s left.`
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
            if (data.session && data.session.status === 'completed') {
                location.reload();
                return;
            }
            session = data.session || null;
            const remaining = session && session.remaining_seconds;
            deadline = performance.now() + (Number.isFinite(remaining) ? Math.max(0, remaining) * 1000 : 0);
            if (session && session.status !== 'pending') {
                setHint(session.failure_reason || 'Registration did not complete. Try again.');
            } else if (!busy) {
                setHint('');
            }
            paint();
        }

        async function refresh() {
            if (busy || document.hidden) return;
            try {
                const {data, ok} = await call(row.dataset.statusUrl);
                if (ok) apply(data);
            } catch {
                /* the next tick retries */
            }
        }

        start.addEventListener('click', async () => {
            if (busy) return;
            busy = true;
            setHint('');
            paint();
            try {
                const {data, ok} = await call(row.dataset.startUrl);
                busy = false;
                if (!ok || data.message) {
                    setHint(data.message || 'Could not start the registration window.');
                    paint();
                    return;
                }
                apply(data);
            } catch {
                busy = false;
                setHint('Could not reach the server. Try again.');
                paint();
            }
        });

        cancel.addEventListener('click', async () => {
            if (busy || !phase()) return;
            busy = true;
            paint();
            try {
                const {data, ok} = await call(row.dataset.cancelUrl, {session_id: session.id});
                busy = false;
                if (ok) apply(data);
            } catch {
                busy = false;
                paint();
            }
        });

        setInterval(() => {
            if (document.hidden) return;
            paint();
            if (phase()) refresh();
        }, 1000);

        // Show a window that is already open for this account (e.g. started before a reload).
        (async () => {
            try {
                const {data, ok} = await call(row.dataset.statusUrl);
                if (ok && data.session && data.session.status === 'pending') apply(data);
            } catch {
                /* the Start button reports any problem */
            }
        })();
    });
})();
