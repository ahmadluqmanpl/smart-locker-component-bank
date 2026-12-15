'use strict';

// Register form: instant feedback when the two password fields differ.
(() => {
    const password = document.getElementById('auth-password');
    const confirm = document.getElementById('auth-password-confirm');
    if (!password || !confirm) return;

    function check() {
        // Leave empty fields to the browser's own `required` handling.
        confirm.setCustomValidity(confirm.value && confirm.value !== password.value
            ? 'The passwords do not match.'
            : '');
    }

    password.addEventListener('input', check);
    confirm.addEventListener('input', check);
    const form = confirm.closest('form');
    if (form) form.addEventListener('submit', check);
})();
