'use strict';

(() => {
    const picker = document.querySelector('[data-schematic-picker]');
    if (!picker) return;

    const input = picker.querySelector('input[type="file"]');
    const error = picker.querySelector('#schematic-error');
    const status = picker.querySelector('[data-schematic-status]');
    const pdf = picker.querySelector('[data-schematic-pdf]');
    const image = picker.querySelector('[data-schematic-image]');
    const clear = picker.querySelector('[data-schematic-clear]');
    if (document.documentElement.classList.contains('js')) {
        document.querySelectorAll('[data-cart-update] [data-step]').forEach(button => { button.hidden = false; });
    }
    let revision = 0;
    let previewUrl;

    function setError(message, blockSubmit = Boolean(message)) {
        error.textContent = message;
        input.setCustomValidity(blockSubmit ? message : '');
        if (message) input.setAttribute('aria-invalid', 'true');
        else input.removeAttribute('aria-invalid');
    }

    function clearPreview() {
        image.hidden = true;
        image.removeAttribute('src');
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = undefined;
        pdf.hidden = true;
        status.textContent = '';
    }

    function fileType(bytes) {
        const startsWith = signature => signature.every((byte, i) => byte === bytes[i]);
        if (startsWith([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return 'image/png';
        if (startsWith([0xff, 0xd8, 0xff])) return 'image/jpeg';
        if (startsWith([0x25, 0x50, 0x44, 0x46, 0x2d])) return 'application/pdf';
        if (startsWith([0x52, 0x49, 0x46, 0x46]) && [0x57, 0x45, 0x42, 0x50].every((byte, i) => bytes[8 + i] === byte)) return 'image/webp';
        return '';
    }

    async function inspectSelection() {
        const selection = ++revision;
        clearPreview();
        setError('');
        const file = input.files[0];
        clear.hidden = !file;
        if (!file) return;

        if (!file.size || file.size > 10 * 1024 * 1024) {
            setError(file.size ? 'The schematic must be 10 MB or smaller.' : 'The schematic file is empty.');
            return;
        }

        input.setCustomValidity('Wait for the schematic file check to finish.');
        status.textContent = 'Checking the selected file…';
        try {
            const type = fileType(new Uint8Array(await file.slice(0, 12).arrayBuffer()));
            if (selection !== revision) return;
            status.textContent = '';
            const filename = file.name.split(/[\\/]/).pop().trim();
            const dot = filename.lastIndexOf('.');
            const suffix = dot > 0 && /[^.]/.test(filename.slice(0, dot)) ? filename.slice(dot).toLowerCase() : '';
            const types = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.pdf': 'application/pdf', '.webp': 'image/webp'};
            if (!type || (suffix && types[suffix] !== type)) {
                setError('Choose a valid PDF, PNG, JPEG or WebP schematic. If it has a file extension, it must match the file contents.');
                return;
            }
            if (type === 'application/pdf') {
                pdf.hidden = false;
                status.textContent = `PDF selected: ${file.name}`;
            } else {
                previewUrl = URL.createObjectURL(file.slice(0, file.size, type));
                image.src = previewUrl;
                status.textContent = `Image selected: ${file.name}`;
            }
            setError('');
        } catch {
            if (selection !== revision) return;
            clearPreview();
            setError('Could not read the schematic file. Choose the file again.');
        }
    }

    image.addEventListener('load', () => { if (previewUrl) image.hidden = false; });
    image.addEventListener('error', () => {
        if (!previewUrl) return;
        clearPreview();
        status.textContent = `File selected: ${input.files[0].name}. Image preview unavailable.`;
    });
    input.addEventListener('change', inspectSelection);
    clear.addEventListener('click', () => {
        ++revision;
        input.value = '';
        clearPreview();
        setError('');
        clear.hidden = true;
        input.focus();
        status.textContent = 'Selected file removed.';
    });
    input.addEventListener('invalid', () => {
        if (input.validity.valueMissing && !error.textContent.trim()) setError('Choose a circuit schematic to submit your request.', false);
    });

    if (typeof DataTransfer === 'function') {
        picker.querySelector('[data-schematic-drop-hint]').hidden = false;
        const isFileDrag = event => Array.from(event.dataTransfer.types).includes('Files');
        picker.addEventListener('dragover', event => {
            if (!isFileDrag(event)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'copy';
            picker.classList.add('is-dragging');
        });
        picker.addEventListener('dragleave', event => {
            if (!picker.contains(event.relatedTarget)) picker.classList.remove('is-dragging');
        });
        picker.addEventListener('drop', event => {
            picker.classList.remove('is-dragging');
            if (!isFileDrag(event)) return;
            event.preventDefault();
            input.focus();
            if (event.dataTransfer.files.length === 1) {
                try {
                    input.files = event.dataTransfer.files;
                    if (input.files.length === 1) {
                        inspectSelection();
                        return;
                    }
                } catch { /* The native picker remains available. */ }
            }
            ++revision;
            input.value = '';
            clearPreview();
            clear.hidden = true;
            setError(event.dataTransfer.files.length > 1 ? 'Choose only one schematic file.' : 'Use the file picker to select your schematic.');
        });
    }

    if (error.textContent.trim()) input.focus();
    else document.querySelector('[data-checkout-error]')?.focus();
    window.addEventListener('pagehide', event => { if (!event.persisted) clearPreview(); });
})();
