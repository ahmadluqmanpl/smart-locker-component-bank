'use strict';

// Keep keyboard focus inside a modal reminder dialog and make the rest of the page
// inert while it is open. Returns a release() function that restores both.
window.containDialogFocus = (dialog, initialFocus) => {
    const selector = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const inerted = [];
    let node = dialog;
    while (node && node !== document.body && node.parentElement) {
        for (const sibling of node.parentElement.children) {
            if (sibling !== node && !sibling.hasAttribute('inert')) {
                sibling.setAttribute('inert', '');
                inerted.push(sibling);
            }
        }
        node = node.parentElement;
    }
    const items = () => [...dialog.querySelectorAll(selector)].filter(el => !el.hidden && el.getClientRects().length > 0);
    function onKey(event) {
        if (event.key !== 'Tab') return;
        const list = items();
        if (!list.length) return;
        const first = list[0], last = list[list.length - 1];
        if (event.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
            event.preventDefault();
            first.focus();
        }
    }
    dialog.addEventListener('keydown', onKey);
    const target = initialFocus || items()[0] || dialog;
    target.focus?.();
    return function release() {
        dialog.removeEventListener('keydown', onKey);
        for (const el of inerted) el.removeAttribute('inert');
    };
};
