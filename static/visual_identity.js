/* ============================================================
   TURNOBOT — CONFIGURADOR DE IDENTIDAD VISUAL
   Sincroniza muestra, HEX, paleta, presets y vista previa.
   No envía ni persiste datos por sí mismo.
   ============================================================ */

(function () {
    "use strict";

    var HEX_RE = /^#[0-9A-Fa-f]{6}$/;

    function clampChannel(value) {
        return Math.max(0, Math.min(255, Math.round(value)));
    }

    function hexToRgb(hex) {
        var cleaned = String(hex || "").replace("#", "");
        if (!HEX_RE.test("#" + cleaned)) {
            return null;
        }
        return [
            parseInt(cleaned.slice(0, 2), 16),
            parseInt(cleaned.slice(2, 4), 16),
            parseInt(cleaned.slice(4, 6), 16),
        ];
    }

    function channelLuminance(channel) {
        var c = clampChannel(channel) / 255;
        return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    }

    function relativeLuminance(hex) {
        var rgb = hexToRgb(hex);
        if (!rgb) {
            return 0;
        }
        return (
            0.2126 * channelLuminance(rgb[0]) +
            0.7152 * channelLuminance(rgb[1]) +
            0.0722 * channelLuminance(rgb[2])
        );
    }

    function contrastRatio(hexA, hexB) {
        var la = relativeLuminance(hexA);
        var lb = relativeLuminance(hexB);
        var lighter = Math.max(la, lb);
        var darker = Math.min(la, lb);
        return (lighter + 0.05) / (darker + 0.05);
    }

    function readableText(background) {
        var lightRatio = contrastRatio("#FFFFFF", background);
        var darkRatio = contrastRatio("#111827", background);
        return lightRatio >= darkRatio ? "#FFFFFF" : "#111827";
    }

    function setSwatch(element, value) {
        if (element) {
            element.style.setProperty("--vi-swatch", value || "#CCCCCC");
        }
    }

    function normalizeHex(value) {
        var raw = String(value || "").trim();
        return raw ? raw.toUpperCase() : "";
    }

    function initMediaEditor(editor) {
        var cards = Array.prototype.slice.call(
            editor.querySelectorAll("[data-vi-media-field]")
        );
        if (!cards.length) {
            return;
        }

        var dialog = editor.querySelector("[data-vi-crop-dialog]");
        var canvas = editor.querySelector("[data-vi-crop-canvas]");
        var zoom = editor.querySelector("[data-vi-zoom]");
        var title = editor.querySelector("[data-vi-crop-title]");
        var error = editor.querySelector("[data-vi-crop-error]");
        var confirmButton = editor.querySelector("[data-vi-crop-confirm]");
        var cancelButton = editor.querySelector("[data-vi-crop-cancel]");
        var context = canvas ? canvas.getContext("2d") : null;
        var activeCard = null;
        var sourceImage = null;
        var dragging = false;
        var lastPointer = null;
        var offsetX = 0;
        var offsetY = 0;
        var maxOffsetX = 0;
        var maxOffsetY = 0;
        var fitScale = 1;

        function externalPreviewUrl(value) {
            if (/^https?:\/\//i.test(value || "")) {
                return "/media/external?url=" + encodeURIComponent(value);
            }
            return value || "";
        }

        function setPreviewImage(image, value) {
            if (!image) {
                return;
            }
            var source = externalPreviewUrl(value);
            image.hidden = !source;
            if (source) {
                image.onerror = function () {
                    image.hidden = true;
                };
                image.onload = function () {
                    image.hidden = false;
                };
                image.src = source;
            } else {
                image.removeAttribute("src");
            }
        }

        function updatePreviewForKey(key, value) {
            if (key === "logo_url") {
                setPreviewImage(editor.querySelector("[data-vi-preview-logo]"), value);
            } else if (key === "cover_image_url") {
                setPreviewImage(editor.querySelector("[data-vi-preview-cover]"), value);
                var cover = editor.querySelector("[data-vi-preview-cover-wrap]");
                if (cover) {
                    cover.hidden = !value;
                }
            } else if (key === "header_bg_image_url") {
                var header = editor.querySelector("[data-vi-preview-header]");
                setPreviewImage(header, value);
                if (header) {
                    header.parentNode.classList.toggle(
                        "has-background-image",
                        Boolean(value)
                    );
                }
            }
        }

        function updateCurrentImage(card, value) {
            var current = card.querySelector("[data-vi-current-image]");
            var empty = card.querySelector("[data-vi-image-empty]");
            var choose = card.querySelector("[data-vi-choose]");
            var remove = card.querySelector("[data-vi-delete]");
            setPreviewImage(current, value);
            if (empty) {
                empty.hidden = Boolean(value);
            }
            if (choose) {
                choose.textContent = value ? "Cambiar imagen" : "Subir imagen";
            }
            if (remove) {
                remove.disabled =
                    !value || card.getAttribute("data-vi-locked") === "true";
            }
            var key = card.getAttribute("data-key");
            updatePreviewForKey(key, value);
        }

        function setButtonsBusy(card, busy) {
            var locked = card.getAttribute("data-vi-locked") === "true";
            var hasValue = Boolean(card.querySelector("[data-vi-url]").value.trim());
            card.querySelectorAll("button").forEach(function (button) {
                if (busy) {
                    button.disabled = true;
                } else if (button.hasAttribute("data-vi-delete")) {
                    button.disabled = locked || !hasValue;
                } else {
                    button.disabled = locked;
                }
            });
        }

        function setStatus(card, message, state) {
            var status = card.querySelector("[data-vi-status]");
            if (status) {
                status.textContent = message || "";
                if (state) {
                    status.setAttribute("data-state", state);
                } else {
                    status.removeAttribute("data-state");
                }
            }
        }

        function constrainOffset() {
            offsetX = Math.max(-maxOffsetX, Math.min(maxOffsetX, offsetX));
            offsetY = Math.max(-maxOffsetY, Math.min(maxOffsetY, offsetY));
        }

        function drawCrop() {
            if (!context || !sourceImage || !canvas) {
                return;
            }
            var scale = fitScale * Number(zoom.value || 1);
            var width = sourceImage.naturalWidth * scale;
            var height = sourceImage.naturalHeight * scale;
            maxOffsetX = Math.max(0, (width - canvas.width) / 2);
            maxOffsetY = Math.max(0, (height - canvas.height) / 2);
            constrainOffset();
            context.clearRect(0, 0, canvas.width, canvas.height);
            context.drawImage(
                sourceImage,
                (canvas.width - width) / 2 + offsetX,
                (canvas.height - height) / 2 + offsetY,
                width,
                height
            );
        }

        function releaseSourceImage() {
            sourceImage = null;
            activeCard = null;
        }

        function closeCrop() {
            if (dialog && dialog.open) {
                dialog.close();
            } else if (dialog) {
                dialog.removeAttribute("open");
            }
            releaseSourceImage();
        }

        function beginCrop(card, file) {
            var cropError = error;
            var extension = String(file.name || "")
                .split(".")
                .pop()
                .toLowerCase();
            if (["png", "jpg", "jpeg", "webp", "ico", "gif"].indexOf(extension) === -1) {
                setStatus(
                    card,
                    "Formato no permitido. Usá PNG, JPG, WEBP, ICO o GIF.",
                    "error"
                );
                return;
            }
            var limit = Number(card.getAttribute("data-max-bytes") || 0);
            if (limit && file.size > limit) {
                setStatus(
                    card,
                    "El archivo supera el límite de " +
                        card.querySelector(".vi-media-limit").textContent.replace("Máximo ", "") +
                        ".",
                    "error"
                );
                return;
            }
            if (!context || !dialog || typeof dialog.showModal !== "function") {
                setStatus(card, "Este navegador no permite abrir el editor de imágenes.", "error");
                return;
            }

            activeCard = card;
            sourceImage = new Image();
            sourceImage.onload = function () {
                var aspect = card.getAttribute("data-aspect");
                if (aspect === "square") {
                    canvas.width = 64;
                    canvas.height = 64;
                } else if (aspect === "wide") {
                    canvas.width = 1280;
                    canvas.height = 720;
                } else {
                    var sourceAspect = sourceImage.naturalWidth / sourceImage.naturalHeight;
                    if (sourceAspect >= 1) {
                        canvas.width = 1000;
                        canvas.height = Math.max(1, Math.round(1000 / sourceAspect));
                    } else {
                        canvas.height = 1000;
                        canvas.width = Math.max(1, Math.round(1000 * sourceAspect));
                    }
                }
                fitScale = Math.max(
                    canvas.width / sourceImage.naturalWidth,
                    canvas.height / sourceImage.naturalHeight
                );
                offsetX = 0;
                offsetY = 0;
                zoom.value = "1";
                title.textContent = "Editar " + card.getAttribute("aria-label");
                cropError.textContent = "";
                drawCrop();
                dialog.showModal();
            };
            sourceImage.onerror = function () {
                setStatus(card, "No se pudo leer la imagen. Probá con otro archivo.", "error");
                releaseSourceImage();
            };
            var reader = new FileReader();
            reader.onload = function () {
                if (typeof reader.result === "string") {
                    sourceImage.src = reader.result;
                }
            };
            reader.onerror = function () {
                setStatus(card, "No se pudo leer la imagen. Probá con otro archivo.", "error");
                releaseSourceImage();
            };
            reader.readAsDataURL(file);
        }

        function sendImage(card, blob, filename) {
            var progress = card.querySelector("[data-vi-progress]");
            var formData = new FormData();
            var xhr = new XMLHttpRequest();
            formData.append("csrf_token", card.getAttribute("data-csrf"));
            formData.append("image", blob, filename);
            setButtonsBusy(card, true);
            progress.hidden = false;
            progress.value = 0;
            setStatus(card, "Subiendo imagen…");
            xhr.open("POST", card.getAttribute("data-upload-url"), true);
            xhr.setRequestHeader("Accept", "application/json");
            xhr.timeout = 120000;
            xhr.upload.onprogress = function (event) {
                if (event.lengthComputable) {
                    progress.value = Math.round((event.loaded / event.total) * 100);
                }
            };
            xhr.onload = function () {
                var response;
                try {
                    response = JSON.parse(xhr.responseText);
                } catch (_parseError) {
                    response = null;
                }
                progress.hidden = true;
                setButtonsBusy(card, false);
                if (xhr.status >= 200 && xhr.status < 300 && response && response.success) {
                    var urlInput = card.querySelector("[data-vi-url]");
                    urlInput.value = response.url;
                    updateCurrentImage(card, response.url);
                    setStatus(card, response.warning || "Imagen guardada.", response.warning ? "" : "success");
                    return;
                }
                var message =
                    response && response.error
                        ? response.error
                        : "No se pudo subir la imagen (HTTP " + xhr.status + ").";
                setStatus(card, message, "error");
            };
            xhr.onerror = function () {
                progress.hidden = true;
                setButtonsBusy(card, false);
                setStatus(card, "Error de conexión al subir la imagen.", "error");
            };
            xhr.ontimeout = function () {
                progress.hidden = true;
                setButtonsBusy(card, false);
                setStatus(card, "La carga tardó demasiado. Intentá nuevamente.", "error");
            };
            xhr.send(formData);
        }

        function deleteImage(card) {
            var formData = new FormData();
            var xhr = new XMLHttpRequest();
            formData.append("csrf_token", card.getAttribute("data-csrf"));
            formData.append("action", "delete");
            setButtonsBusy(card, true);
            setStatus(card, "Eliminando imagen…");
            xhr.open("POST", card.getAttribute("data-upload-url"), true);
            xhr.setRequestHeader("Accept", "application/json");
            xhr.onload = function () {
                var response;
                try {
                    response = JSON.parse(xhr.responseText);
                } catch (_parseError) {
                    response = null;
                }
                setButtonsBusy(card, false);
                if (xhr.status >= 200 && xhr.status < 300 && response && response.success) {
                    card.querySelector("[data-vi-url]").value = "";
                    updateCurrentImage(card, "");
                    setStatus(card, response.warning || "Imagen eliminada.", "success");
                    return;
                }
                setStatus(
                    card,
                    (response && response.error) || "No se pudo eliminar la imagen.",
                    "error"
                );
            };
            xhr.onerror = function () {
                setButtonsBusy(card, false);
                setStatus(card, "Error de conexión al eliminar la imagen.", "error");
            };
            xhr.send(formData);
        }

        cards.forEach(function (card) {
            var fileInput = card.querySelector("[data-vi-file-input]");
            var urlInput = card.querySelector("[data-vi-url]");
            card.querySelector("[data-vi-choose]").addEventListener("click", function () {
                fileInput.click();
            });
            card.querySelector("[data-vi-delete]").addEventListener("click", function () {
                deleteImage(card);
            });
            fileInput.addEventListener("change", function () {
                if (fileInput.files && fileInput.files[0]) {
                    beginCrop(card, fileInput.files[0]);
                }
                fileInput.value = "";
            });
            urlInput.addEventListener("input", function () {
                updateCurrentImage(card, urlInput.value.trim());
            });
            updateCurrentImage(card, urlInput.value.trim());
        });

        zoom.addEventListener("input", drawCrop);
        canvas.addEventListener("pointerdown", function (event) {
            if (!sourceImage) {
                return;
            }
            dragging = true;
            canvas.setPointerCapture(event.pointerId);
            var rect = canvas.getBoundingClientRect();
            lastPointer = {
                x: (event.clientX - rect.left) * (canvas.width / rect.width),
                y: (event.clientY - rect.top) * (canvas.height / rect.height),
            };
        });
        canvas.addEventListener("pointermove", function (event) {
            if (!dragging || !lastPointer) {
                return;
            }
            var rect = canvas.getBoundingClientRect();
            var point = {
                x: (event.clientX - rect.left) * (canvas.width / rect.width),
                y: (event.clientY - rect.top) * (canvas.height / rect.height),
            };
            offsetX += point.x - lastPointer.x;
            offsetY += point.y - lastPointer.y;
            lastPointer = point;
            drawCrop();
        });
        ["pointerup", "pointercancel", "lostpointercapture"].forEach(function (name) {
            canvas.addEventListener(name, function () {
                dragging = false;
                lastPointer = null;
            });
        });
        cancelButton.addEventListener("click", closeCrop);
        dialog.addEventListener("close", releaseSourceImage);
        confirmButton.addEventListener("click", function () {
            if (!activeCard || !sourceImage) {
                return;
            }
            var card = activeCard;
            var type = card.getAttribute("data-aspect") === "wide" ? "image/jpeg" : "image/png";
            var filename = type === "image/jpeg" ? "edited.jpg" : "edited.png";
            var output = canvas;
            if (type === "image/jpeg") {
                output = document.createElement("canvas");
                output.width = canvas.width;
                output.height = canvas.height;
                var outputContext = output.getContext("2d");
                outputContext.fillStyle = "#FFFFFF";
                outputContext.fillRect(0, 0, output.width, output.height);
                outputContext.drawImage(canvas, 0, 0);
            }
            output.toBlob(
                function (blob) {
                    if (!blob) {
                        error.textContent = "No se pudo preparar la imagen editada.";
                        return;
                    }
                    closeCrop();
                    sendImage(card, blob, filename);
                },
                type,
                0.9
            );
        });
    }

    function initEditor(editor) {
        initMediaEditor(editor);
        var colorFields = Array.prototype.slice.call(
            editor.querySelectorAll("[data-vi-color-field]")
        );
        if (!colorFields.length) {
            return;
        }

        var preview = editor.querySelector("[data-vi-preview]");
        var fontSelect = editor.querySelector("[data-vi-font]");
        var colorForm = editor.querySelector("[data-vi-color-form]");
        var presetForm = editor.querySelector("[data-vi-preset-form]");
        var presetNote = editor.querySelector("[data-vi-preset-note]");

        function colorField(key) {
            return colorFields.find(function (field) {
                return field.getAttribute("data-key") === key;
            });
        }

        function colorInput(key) {
            var field = colorField(key);
            return field ? field.querySelector('input[type="color"]') : null;
        }

        function hexInput(key) {
            var field = colorField(key);
            return field ? field.querySelector("[data-vi-hex]") : null;
        }

        function fieldValues() {
            var values = {};
            colorFields.forEach(function (field) {
                var key = field.getAttribute("data-key");
                var input = field.querySelector('input[type="color"]');
                if (key && input) {
                    values[key] = normalizeHex(input.value);
                }
            });
            if (fontSelect) {
                values.font_family = fontSelect.value;
            }
            var overlayInput = editor.querySelector("[data-vi-overlay]");
            if (overlayInput) {
                values.header_overlay_opacity = overlayInput.value;
            }
            return values;
        }

        function lockedKeys() {
            return colorFields
                .filter(function (field) {
                    var input = field.querySelector('input[type="color"]');
                    return input && input.disabled;
                })
                .map(function (field) {
                    return field.getAttribute("data-key");
                });
        }

        function updatePalette(key, value) {
            var item = editor.querySelector('[data-vi-palette-item="' + key + '"]');
            if (!item) {
                return;
            }
            setSwatch(item.querySelector("[data-vi-palette-swatch]"), value);
            var hex = item.querySelector("[data-vi-palette-hex]");
            if (hex) {
                hex.textContent = value;
            }
        }

        function updateContrastItem(key, foreground, background) {
            var item = editor.querySelector('[data-vi-contrast-pair="' + key + '"]');
            if (!item || !HEX_RE.test(foreground || "") || !HEX_RE.test(background || "")) {
                return;
            }
            var ratio = contrastRatio(foreground, background);
            var passes = ratio >= 4.5;
            item.setAttribute("data-state", passes ? "pass" : "fail");
            var value = item.querySelector("[data-vi-contrast-value]");
            if (value) {
                value.textContent = ratio.toFixed(2) + ":1 · " + (passes ? "Cumple" : "No cumple");
            }
        }

        function updateContrast(values) {
            updateContrastItem(
                "text",
                values.page_text_color,
                values.page_background_color
            );
            updateContrastItem(
                "button",
                values.button_text_color,
                values.button_bg_color
            );
        }

        function updatePreview(values) {
            if (preview) {
                preview.style.setProperty("--vi-primary", values.primary_color || "#1463FF");
                preview.style.setProperty(
                    "--vi-secondary",
                    values.secondary_color || "#0B1B3A"
                );
                preview.style.setProperty(
                    "--vi-bg",
                    values.page_background_color || "#EAF4FF"
                );
                preview.style.setProperty("--vi-text", values.page_text_color || "#102A56");
                preview.style.setProperty(
                    "--vi-button-bg",
                    values.button_bg_color || values.primary_color || "#1463FF"
                );
                preview.style.setProperty(
                    "--vi-button-text",
                    values.button_text_color || "#FFFFFF"
                );
                preview.style.setProperty(
                    "--vi-on-primary",
                    readableText(values.primary_color || "#1463FF")
                );
                preview.style.setProperty(
                    "--vi-on-secondary",
                    readableText(values.secondary_color || "#0B1B3A")
                );
                if (values.font_family) {
                    var safeFont = String(values.font_family).replace(/["\\]/g, "");
                    preview.style.setProperty(
                        "--vi-font",
                        '"' + safeFont + '", system-ui, sans-serif'
                    );
                }
                var header = editor.querySelector("[data-vi-preview-header]");
                if (header) {
                    var overlay = Number(values.header_overlay_opacity);
                    overlay = Number.isFinite(overlay) ? Math.max(0, Math.min(1, overlay)) : 0.55;
                    header.parentNode.style.setProperty("--vi-overlay-opacity", String(overlay));
                }
            }
            updateContrast(values);
        }

        function setHexError(field, message) {
            var hex = field.querySelector("[data-vi-hex]");
            var error = field.querySelector("[data-vi-hex-error]");
            if (hex) {
                if (message) {
                    hex.setAttribute("aria-invalid", "true");
                } else {
                    hex.removeAttribute("aria-invalid");
                }
            }
            if (error) {
                error.textContent = message || "";
                error.hidden = !message;
            }
        }

        function applyHex(field) {
            var key = field.getAttribute("data-key");
            var hex = field.querySelector("[data-vi-hex]");
            var input = field.querySelector('input[type="color"]');
            if (!hex || !input || input.disabled) {
                return true;
            }
            var value = normalizeHex(hex.value);
            if (!HEX_RE.test(value)) {
                setHexError(field, "Usá un HEX válido de 6 dígitos (#RRGGBB).");
                return false;
            }
            setHexError(field, "");
            hex.value = value;
            input.value = value;
            setSwatch(field.querySelector("[data-vi-swatch]"), value);
            updatePalette(key, value);
            updatePreview(fieldValues());
            clearPresetNote();
            return true;
        }

        function clearPresetNote() {
            if (presetNote) {
                presetNote.textContent = "";
            }
        }

        function applyPresetPreview(card) {
            var values = {
                primary_color: card.getAttribute("data-primary-color") || "",
                secondary_color: card.getAttribute("data-secondary-color") || "",
                page_background_color:
                    card.getAttribute("data-page-background-color") || "",
                page_text_color: card.getAttribute("data-page-text-color") || "",
                button_bg_color: card.getAttribute("data-button-bg-color") || "",
                button_text_color: card.getAttribute("data-button-text-color") || "",
                font_family: card.getAttribute("data-font-family") || "",
            };

            lockedKeys().forEach(function (key) {
                var input = colorInput(key);
                if (input) {
                    values[key] = normalizeHex(input.value);
                }
            });

            updatePreview(values);
            if (presetNote) {
                var name = card.getAttribute("data-preset-name") || "";
                presetNote.textContent =
                    "Vista previa del preset " +
                    name +
                    ". Presioná “Aplicar preset” para guardarlo.";
            }
        }

        colorFields.forEach(function (field) {
            var key = field.getAttribute("data-key");
            var input = field.querySelector('input[type="color"]');
            var hex = field.querySelector("[data-vi-hex]");
            if (!input || !hex) {
                return;
            }

            setSwatch(field.querySelector("[data-vi-swatch]"), input.value);

            input.addEventListener("input", function () {
                var value = normalizeHex(input.value);
                hex.value = value;
                setHexError(field, "");
                setSwatch(field.querySelector("[data-vi-swatch]"), value);
                updatePalette(key, value);
                updatePreview(fieldValues());
                clearPresetNote();
            });

            hex.addEventListener("input", function () {
                var value = normalizeHex(hex.value);
                if (HEX_RE.test(value)) {
                    setHexError(field, "");
                    input.value = value;
                    setSwatch(field.querySelector("[data-vi-swatch]"), value);
                    updatePalette(key, value);
                    updatePreview(fieldValues());
                    clearPresetNote();
                }
            });

            hex.addEventListener("blur", function () {
                applyHex(field);
            });
        });

        if (fontSelect) {
            fontSelect.addEventListener("change", function () {
                updatePreview(fieldValues());
                clearPresetNote();
            });
        }

        var overlayInput = editor.querySelector("[data-vi-overlay]");
        if (overlayInput) {
            overlayInput.addEventListener("input", function () {
                updatePreview(fieldValues());
            });
        }

        if (presetForm) {
            presetForm.addEventListener("change", function (event) {
                var target = event.target;
                if (!target || target.name !== "theme_preset") {
                    return;
                }
                var card = target.closest("[data-vi-preset]");
                if (card && target.checked) {
                    applyPresetPreview(card);
                }
            });
        }

        if (colorForm) {
            colorForm.addEventListener("submit", function (event) {
                var firstInvalid = null;
                colorFields.forEach(function (field) {
                    var input = field.querySelector('input[type="color"]');
                    if (input && input.disabled) {
                        return;
                    }
                    if (!applyHex(field) && !firstInvalid) {
                        firstInvalid = field;
                    }
                });
                if (firstInvalid) {
                    event.preventDefault();
                    var hex = firstInvalid.querySelector("[data-vi-hex]");
                    if (hex) {
                        hex.focus();
                    }
                }
            });
        }

        updatePreview(fieldValues());
    }

    function boot() {
        Array.prototype.slice
            .call(document.querySelectorAll("[data-vi-editor]"))
            .forEach(initEditor);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", boot);
    } else {
        boot();
    }
})();
