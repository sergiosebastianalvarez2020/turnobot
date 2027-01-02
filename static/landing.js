(function() {
    'use strict';

    const form = window.formData = {
        servicio: null,
        fecha: null,
        hora: null,
        resourceId: null,
        nombre: '',
        telefono: '',
        email: ''
    };
    form.modality = 'local';
    form.domicilioQuote = null;
    form.groupServices = null;
    form.technicalVisit = false;

    const reservationKey = document.querySelector('input[name="idempotency_key"]')?.value || window.crypto.randomUUID();

    const otpState = {
        verificationId: null,
        verified: false,
        requestPending: false,
        confirmPending: false
    };

    const getSlug = () => {
        if (typeof BUSINESS_SLUG !== 'undefined' && BUSINESS_SLUG) return BUSINESS_SLUG;
        const m = /^\/b\/([^/]+)/.exec(window.location.pathname);
        return m ? m[1] : null;
    };

    function showError(message) {
        const banner = document.getElementById('errorBanner');
        const msg = document.getElementById('errorMessage');
        if (banner && msg) {
            msg.textContent = message;
            banner.classList.add('show');
        }
    }

    function clearError() {
        const banner = document.getElementById('errorBanner');
        if (banner) {
            banner.classList.remove('show');
        }
    }

    function showStep(step) {
        document.querySelectorAll('.wizard-step').forEach(function(el) {
            el.classList.remove('active');
            el.style.display = 'none';
        });
        const target = document.getElementById('step' + step);
        if (target) {
            target.classList.add('active');
            target.style.display = 'block';
        }

        document.querySelectorAll('.progress-dot').forEach(function(dot) {
            dot.classList.remove('active');
        });
        document.querySelectorAll('.progress-dot[data-step]').forEach(function(dot) {
            if (Number.parseInt(dot.getAttribute('data-step')) <= step) {
                dot.classList.add('active');
            }
        });

        const backButton = document.getElementById('backButton');
        if (backButton) {
            if (step === 1) {
                backButton.style.display = 'none';
            } else {
                backButton.style.display = 'flex';
            }
        }
        if (step === 4) {
            initFormFromPage();
            updateConfirmation();
            validateForm();
        }
    }

    function nextStep(step) {
        if (step === 2) {
            if (!form.servicio) {
                showError('Seleccioná un servicio para continuar.');
                return;
            }
        }
        if (step === 3 && form.modality === 'domicilio' && !form.domicilioQuote) {
            showError('Consultá y confirmá la cobertura y la tarifa antes de elegir horario.');
            return;
        }
        clearError();
        if (step === 2) {
            initCalendar();
            loadAvailability();
        }
        if (step === 4) {
            updateConfirmation();
        }
        showStep(step);
    }

    function prevStep(step) {
        clearError();
        showStep(step);
    }

    function goBack() {
        const current = Number.parseInt(getCurrentStep()) || 1;
        if (current > 1) {
            prevStep(current - 1);
        }
    }

    function getCurrentStep() {
        const active = document.querySelector('.wizard-step.active');
        if (active) {
            return active.getAttribute('data-step');
        }
        return '1';
    }

    function selectService(serviceName) {
        clearError();
        form.servicio = serviceName;
        form.fecha = null;
        form.hora = null;
        form.resourceId = null;
        updateDomicilioModes();

        document.querySelectorAll('.service-option').forEach(function(el) {
            el.classList.remove('selected');
        });
        const selected = document.querySelector('.service-option[data-service="' + escapeCss(serviceName) + '"]');
        if (selected) {
            selected.classList.add('selected');
            selected.setAttribute('aria-selected', 'true');
        }

        const nameSpan = document.getElementById('selectedServiceName');
        if (nameSpan) {
            nameSpan.textContent = serviceName;
        }

        const nextBtn = document.getElementById('nextToStep2');
        if (nextBtn) {
            nextBtn.disabled = false;
        }
    }

    function escapeCss(str) {
        return str.replaceAll('"', String.raw`\"`).replaceAll('\\', String.raw`\\`);
    }

    function updateConfirmation() {
        const serviceEl = document.getElementById('confirmService');
        const dateEl = document.getElementById('confirmDate');
        const timeEl = document.getElementById('confirmTime');
        const nameEl = document.getElementById('confirmName');
        const phoneEl = document.getElementById('confirmPhone');
        const emailEl = document.getElementById('confirmEmail');

        if (serviceEl) serviceEl.textContent = form.servicio || '-';
        if (dateEl) dateEl.textContent = formatDate(form.fecha) || '-';
        if (timeEl) timeEl.textContent = form.hora || '-';
        if (nameEl) nameEl.textContent = form.nombre || '-';
        if (phoneEl) phoneEl.textContent = form.telefono || '-';
        if (emailEl) emailEl.textContent = form.email || '-';
        const domSummary = document.getElementById('domSummary');
        if (domSummary) {
            domSummary.hidden = form.modality !== 'domicilio';
            if (form.modality === 'domicilio' && form.domicilioQuote) {
                document.getElementById('domSummaryText').textContent =
                    form.domicilioQuote.zone + ' · servicio ' + money(form.domicilioQuote.service_cents) +
                    ' + traslado ' + money(form.domicilioQuote.travel_cents) +
                    ' = ' + money(form.domicilioQuote.total_cents) + ' ' + form.domicilioQuote.currency;
            }
        }

        const formServicio = document.getElementById('formServicio');
        const formFecha = document.getElementById('formFecha');
        const formHora = document.getElementById('formHora');
        const formResourceId = document.getElementById('formResourceId');

        if (formServicio) formServicio.value = form.servicio || '';
        if (formFecha) formFecha.value = form.fecha || '';
        if (formHora) formHora.value = form.hora || '';
        if (formResourceId) formResourceId.value = form.resourceId || '';
    }

    function formatDate(dateStr) {
        if (!dateStr) return '';
        const parts = dateStr.split('-');
        if (parts.length !== 3) return dateStr;
        const day = parts[2];
        const month = parts[1];
        const year = parts[0];
        const monthNames = [
            'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
            'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'
        ];
        return Number.parseInt(day) + ' de ' + monthNames[Number.parseInt(month) - 1] + ' de ' + year;
    }

    function loadAvailability() {
        if (!form.fecha) {
            return;
        }
        if (form.modality === 'domicilio' && (!form.domicilioQuote || !form.resourceId)) return;

        const loading = document.getElementById('timeLoading');
        const timeGrid = document.getElementById('timeGrid');

        if (loading) loading.style.display = 'block';
        if (timeGrid) timeGrid.style.display = 'none';

        const slug = getSlug();
        const apiBase = slug ? '/b/' + slug : '';
        const url = apiBase + '/api/disponibilidad/' + form.fecha;

        const availabilityParams = new URLSearchParams({servicio: form.servicio || ''});
        if (form.resourceId) availabilityParams.set('resource_id', form.resourceId);
        if (form.modality === 'domicilio') {
            availabilityParams.set('modality', 'domicilio');
            availabilityParams.set('locality', document.getElementById('domLocality').value.trim());
            availabilityParams.set('zone', document.getElementById('domZone').value);
            if (form.groupServices) availabilityParams.set('group_services', JSON.stringify(form.groupServices));
            if (form.technicalVisit) availabilityParams.set('technical_visit', '1');
        }
        fetch(url + '?' + availabilityParams.toString())
            .then(function(response) {
                if (response.status === 429) {
                    throw new Error('RATE_LIMITED');
                }
                if (!response.ok) {
                    throw new Error('Error al cargar disponibilidad');
                }
                return response.json();
            })
            .then(function(data) {
                if (loading) loading.style.display = 'none';
                if (timeGrid) timeGrid.style.display = 'grid';

                if (data.success && data.horarios_disponibles) {
                    renderTimeSlots(data.horarios_disponibles);
                } else {
                    if (data.code === 'RATE_LIMITED') {
                        showError('Demasiadas solicitudes. Esperá un momento antes de consultar horarios nuevamente.');
                    } else {
                        showError(data.error || 'No se pudieron cargar los horarios disponibles.');
                    }
                }
            })
            .catch(function(error) {
                if (loading) loading.style.display = 'none';
                if (timeGrid) timeGrid.style.display = 'block';
                if (error.message === 'RATE_LIMITED') {
                    showError('Demasiadas solicitudes. Esperá un momento antes de consultar horarios nuevamente.');
                } else {
                    showError('Error al cargar los horarios: ' + error.message);
                }
            });
    }

    function renderTimeSlots(slots) {
        const grid = document.getElementById('timeGrid');
        if (!grid) return;

        grid.innerHTML = '';

        if (!slots || slots.length === 0) {
            grid.innerHTML = '<div style="text-align: center; padding: 24px; color: var(--text-muted);">No hay horarios disponibles para esta fecha</div>';
            return;
        }

        slots.forEach(function(slot) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'time-option';
            btn.textContent = slot;
            btn.onclick = function() {
                selectTimeSlot(slot);
            };
            grid.appendChild(btn);
        });
    }

    function selectTimeSlot(timeStr) {
        clearError();
        form.hora = timeStr;

        document.querySelectorAll('.time-option').forEach(function(el) {
            el.classList.remove('selected');
        });
        const selected = Array.from(document.querySelectorAll('.time-option')).find(function(el) {
            return el.textContent.trim() === timeStr;
        });
        if (selected) {
            selected.classList.add('selected');
        }

        const nextBtn = document.getElementById('nextToStep3');
        if (nextBtn) {
            nextBtn.disabled = false;
        }
    }

    function initFormFromPage() {
        const params = new URLSearchParams(window.location.search);
        form.servicio = form.servicio || document.getElementById('formServicio')?.value || params.get('servicio') || null;
        form.fecha = form.fecha || document.getElementById('formFecha')?.value || params.get('fecha') || null;
        form.hora = form.hora || document.getElementById('formHora')?.value || params.get('hora') || null;
        form.resourceId = form.resourceId || document.getElementById('formResourceId')?.value || params.get('resource_id') || null;
        const nombre = document.getElementById('nombre');
        const telefono = document.getElementById('telefono');
        const email = document.getElementById('email');
        if (nombre?.value) form.nombre = nombre.value.trim();
        if (telefono?.value) form.telefono = telefono.value.replace(/\D/g, '');
        if (email?.value) form.email = email.value.trim();
    }

    function setupFormValidation() {
        const nombre = document.getElementById('nombre');
        const telefono = document.getElementById('telefono');
        const email = document.getElementById('email');
        const nextBtn = document.getElementById('nextToStep4');

        if (nombre) {
            nombre.addEventListener('input', function() {
                form.nombre = nombre.value.trim();
                validateForm();
            });
        }

        if (telefono) {
            telefono.addEventListener('input', function() {
                let value = telefono.value.replace(/\D/g, '');
                form.telefono = value;
                telefono.value = value;
                validateForm();
            });
        }
        if (email) {
            email.addEventListener('input', function() {
                form.email = email.value.trim();
            });
        }
        const termsBox = document.getElementById('termsAccepted');
        if (termsBox) {
            termsBox.addEventListener('change', function() {
                validateForm();
            });
        }

        initFormFromPage();
        if (nextBtn) {
            validateForm();
        }
    }

    function otpRequired() {
        return !!document.getElementById('otpBox');
    }

    function setOtpStatus(id, message, isError) {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = message || '';
        el.style.color = isError ? '#b91c1c' : 'var(--text-secondary)';
    }

    function resetOtpVerification() {
        otpState.verificationId = null;
        otpState.verified = false;
        const confirmStatus = document.getElementById('otpConfirmStatus');
        if (confirmStatus) {
            confirmStatus.textContent = '';
            confirmStatus.style.color = 'var(--text-secondary)';
        }
        const codeInput = document.getElementById('otpCode');
        if (codeInput) codeInput.value = '';
    }

    function validateForm() {
        const nombre = document.getElementById('nombre');
        const telefono = document.getElementById('telefono');
        const nextBtn = document.getElementById('nextToStep4');

        if (!nombre || !telefono || !nextBtn) return;

        const nombreValid = nombre.value.trim().length >= 2;
        const telefonoValid = telefono.value.trim().length >= 7 && /^\d+$/.test(telefono.value.trim());
        const otpOk = !otpRequired() || otpState.verified || window.customerIdentityAuthenticated?.();
        const step3Valid = nombreValid && telefonoValid && otpOk;

        nextBtn.disabled = !step3Valid;

        const confirmBtn = document.getElementById('confirmButton');
        if (confirmBtn) {
            const termsBox = document.getElementById('termsAccepted');
            const termsOk = !termsBox || termsBox.checked;
            const step4Valid = step3Valid && !!form.servicio && !!form.fecha && !!form.hora && termsOk;
            confirmBtn.disabled = !step4Valid;
        }
    }

    async function requestOtp() {
        if (!otpRequired() || otpState.requestPending) return;
        clearError();
        const telefono = document.getElementById('telefono');
        const csrfToken = document.querySelector('input[name="csrf_token"]')?.value || '';
        const channel = document.getElementById('otpChannel')?.value || 'phone';
        const destination = channel === 'email' ? (document.getElementById('email')?.value || '').trim() : (telefono ? telefono.value.trim() : '');
        if (!destination || destination.length < 7) {
            setOtpStatus('otpRequestStatus', 'Ingresá un teléfono válido antes de solicitar el código.', true);
            return;
        }
        otpState.requestPending = true;
        const btn = document.getElementById('otpRequestBtn');
        if (btn) { btn.disabled = true; btn.textContent = 'Enviando...'; }
        setOtpStatus('otpRequestStatus', 'Solicitando código...', false);
        try {
            const slug = getSlug();
        const apiBase = slug ? '/b/' + slug : '';
            const resp = await fetch(apiBase + '/api/verify/request', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(window.customerIdentityHeaders ? window.customerIdentityHeaders() : {}) },
                credentials: 'same-origin',
                body: JSON.stringify({
                    csrf_token: csrfToken,
                    channel: channel,
                    destination: destination,
                    purpose: 'booking'
                })
            });
            const data = await resp.json().catch(() => ({}));
            if (resp.ok && data?.ok && data.verification_id) {
                otpState.verificationId = data.verification_id;
                otpState.verified = false;
                setOtpStatus('otpRequestStatus', 'Código enviado. Revisalo e ingresalo para confirmar.', false);
                setOtpStatus('otpConfirmStatus', '', false);
            } else {
                setOtpStatus('otpRequestStatus', (data?.error) ? data.error : 'No se pudo enviar el código.', true);
            }
        } catch (e) {
            setOtpStatus('otpRequestStatus', 'Error al solicitar el código.', true);
        } finally {
            otpState.requestPending = false;
            if (btn) { btn.disabled = false; btn.textContent = 'Enviar código'; }
            validateForm();
        }
    }

    async function confirmOtp() {
        if (!otpRequired() || otpState.confirmPending) return;
        clearError();
        const csrfToken = document.querySelector('input[name="csrf_token"]')?.value || '';
        const code = (document.getElementById('otpCode')?.value || '').trim();
        if (!otpState.verificationId) {
            setOtpStatus('otpConfirmStatus', 'Primero solicitá un código.', true);
            return;
        }
        if (!code) {
            setOtpStatus('otpConfirmStatus', 'Ingresá el código recibido.', true);
            return;
        }
        otpState.confirmPending = true;
        const btn = document.getElementById('otpConfirmBtn');
        if (btn) { btn.disabled = true; btn.textContent = 'Confirmando...'; }
        setOtpStatus('otpConfirmStatus', 'Verificando código...', false);
        try {
            const slug = getSlug();
        const apiBase = slug ? '/b/' + slug : '';
            const resp = await fetch(apiBase + '/api/verify/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(window.customerIdentityHeaders ? window.customerIdentityHeaders() : {}) },
                credentials: 'same-origin',
                body: JSON.stringify({
                    csrf_token: csrfToken,
                    verification_id: otpState.verificationId,
                    code: code,
                    purpose: 'booking',
                    consent_granted: document.getElementById('otpIdentityConsent')?.checked === true,
                    remember_device: document.getElementById('rememberCustomerDevice')?.checked === true,
                    display_name: document.getElementById('nombre')?.value || ''
                })
            });
            const data = await resp.json().catch(() => ({}));
            if (resp.ok && data?.ok) {
                otpState.verified = true;
                if (window.refreshCustomerIdentity) window.refreshCustomerIdentity();
                setOtpStatus('otpConfirmStatus', 'Contacto verificado correctamente.', false);
            } else {
                otpState.verified = false;
                setOtpStatus('otpConfirmStatus', (data?.error) ? data.error : 'No se pudo confirmar el código.', true);
            }
        } catch (e) {
            otpState.verified = false;
            setOtpStatus('otpConfirmStatus', 'Error al confirmar el código.', true);
        } finally {
            otpState.confirmPending = false;
            if (btn) { btn.disabled = false; btn.textContent = 'Confirmar código'; }
            validateForm();
        }
    }

    function setupOtp() {
        if (!otpRequired()) return;
        const reqBtn = document.getElementById('otpRequestBtn');
        const confBtn = document.getElementById('otpConfirmBtn');
        const tel = document.getElementById('telefono');
        const code = document.getElementById('otpCode');
        if (reqBtn) reqBtn.addEventListener('click', function() { requestOtp(); });
        if (confBtn) confBtn.addEventListener('click', function() { confirmOtp(); });
        if (tel) tel.addEventListener('input', function() {
            // Si cambia el teléfono luego de verificar, se invalida la verificación local.
            if (otpState.verified || otpState.verificationId) {
                resetOtpVerification();
                setOtpStatus('otpRequestStatus', 'El teléfono cambió. Solicitá un nuevo código.', false);
                validateForm();
            }
        });
        if (code) code.addEventListener('input', function() {
            if (otpState.verified) {
                otpState.verified = false;
                setOtpStatus('otpConfirmStatus', '', false);
                validateForm();
            }
        });
    }

    function submitReservation() {
        clearError();
        if (otpRequired() && !otpState.verified && !window.customerIdentityAuthenticated?.()) {
            showError('Confirmá tu código de verificación antes de reservar.');
            return;
        }
        const termsBox = document.getElementById('termsAccepted');
        if (termsBox && !termsBox.checked) {
            showError('Debés aceptar los Términos y Condiciones vigentes para confirmar tu reserva.');
            termsBox.focus();
            return;
        }
        const termsVersion = document.getElementById('termsVersion')?.value || '2026-12-26';
        const confirmBtn = document.getElementById('confirmButton');
        if (confirmBtn) {
            confirmBtn.disabled = true;
            confirmBtn.textContent = 'Reservando...';
        }

        const slug = getSlug();
        const apiBase = slug ? '/b/' + slug : '';
        const csrfToken = document.querySelector('input[name="csrf_token"]')?.value || '';

        const honeypotInput = document.querySelector('input[name^="hp_"]');
        const honeypotName = honeypotInput ? honeypotInput.name : '';
        const honeypotValue = honeypotInput ? honeypotInput.value : '';
        const formRenderedAtInput = document.querySelector('input[name="form_rendered_at"]');
        const formRenderedAt = formRenderedAtInput ? formRenderedAtInput.value : '';

        const payload = {
            csrf_token: csrfToken,
            nombre: form.nombre,
            telefono: form.telefono,
            email: form.email,
            servicio: form.servicio,
            fecha: form.fecha,
            hora: form.hora,
            idempotency_key: reservationKey,
            terms_accepted: true,
            terms_version: termsVersion
        };
        if (honeypotName) {
            payload[honeypotName] = honeypotValue;
        }
        if (formRenderedAt) {
            payload.form_rendered_at = formRenderedAt;
        }
        if (form.resourceId) {
            payload.resource_id = form.resourceId;
        }
        if (form.modality === 'domicilio') {
            if (!form.domicilioQuote) {
                showError('Consultá la tarifa antes de confirmar.');
                if (confirmBtn) confirmBtn.disabled = false;
                return;
            }
            payload.modality = 'domicilio';
            payload.domicilio_location = domicilioLocation();
            payload.accepted_total_cents = form.domicilioQuote.total_cents;
            if (form.groupServices) payload.group_services = form.groupServices;
            if (form.technicalVisit) payload.technical_visit_description = document.getElementById('domTechnicalDescription').value.trim();
        }

        fetch(apiBase + '/reservar/confirmar', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest', ...(window.customerIdentityHeaders ? window.customerIdentityHeaders() : {})
            },
            body: JSON.stringify(payload),
            credentials: 'same-origin'
        })
            .then(function(response) {
                return response.json();
            })
            .then(function(data) {
                if (confirmBtn) {
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = 'Confirmar reserva';
                }

                if (data.success) {
                    window.location.href = apiBase + '?reserva=ok';
                } else {
                    if (data.code === 'email_required') {
                        showError(data.error || 'El email es obligatorio para poder enviarte la confirmación del turno.');
                        const emailInput = document.getElementById('email');
                        if (emailInput) {
                            emailInput.focus();
                        }
                    } else {
                        showError(data.error || 'No se pudo reservar el turno. Por favor, intentá nuevamente.');
                    }
                }
            })
            .catch(function(error) {
                if (confirmBtn) {
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = 'Confirmar reserva';
                }
                showError('Error al reservar el turno: ' + error.message);
            });
    }

    let calendarInitialized = false;

    function initCalendar() {
        if (calendarInitialized) return;
        calendarInitialized = true;
        let currentDate = new Date();
        let selectedDate = null;
        if (form.fecha && /^\d{4}-\d{2}-\d{2}$/.test(form.fecha)) {
            const restoredDate = new Date(form.fecha + 'T12:00:00');
            if (!Number.isNaN(restoredDate.getTime())) {
                currentDate = new Date(restoredDate);
                selectedDate = restoredDate;
            }
        }

        const monthYearEl = document.getElementById('currentMonthYear');
        const gridEl = document.getElementById('calendarGrid');

        if (!monthYearEl || !gridEl) return;

        function renderCalendar(date) {
            const year = date.getFullYear();
            const month = date.getMonth();
            const firstDay = new Date(year, month, 1);
            const startDate = new Date(firstDay);
            startDate.setDate(startDate.getDate() - firstDay.getDay());

            const monthNames = [
                'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
                'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'
            ];

            monthYearEl.textContent = monthNames[month] + ' ' + year;
            gridEl.innerHTML = '';

            const dayHeaders = ['Dom', 'Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb'];
            dayHeaders.forEach(function(day) {
                const header = document.createElement('div');
                header.className = 'calendar-header';
                header.textContent = day;
                gridEl.appendChild(header);
            });

            const today = new Date();
            today.setHours(0, 0, 0, 0);

            for (let i = 0; i < 42; i++) {
                const day = new Date(startDate);
                day.setDate(day.getDate() + i);
                day.setHours(0, 0, 0, 0);

                const dayEl = document.createElement('div');
                dayEl.className = 'calendar-day';

                const dayMonth = day.getMonth();
                if (dayMonth !== month) {
                    dayEl.classList.add('other-month');
                }

                if (day < today) {
                    dayEl.classList.add('disabled');
                    dayEl.textContent = day.getDate();
                } else {
                    dayEl.textContent = day.getDate();
                    dayEl.onclick = function() {
                        selectDate(day);
                    };

                    if (selectedDate && day.toDateString() === selectedDate.toDateString()) {
                        dayEl.classList.add('selected');
                    }
                }

                gridEl.appendChild(dayEl);
            }
        }

        function selectDate(day) {
            selectedDate = day;
            const year = day.getFullYear();
            const month = String(day.getMonth() + 1).padStart(2, '0');
            const dayNum = String(day.getDate()).padStart(2, '0');
            const dateStr = year + '-' + month + '-' + dayNum;

            form.fecha = dateStr;

            document.querySelectorAll('.calendar-day').forEach(function(el) {
                el.classList.remove('selected');
            });
            const selected = Array.from(gridEl.querySelectorAll('.calendar-day')).find(function(el) {
                return el.textContent.trim() === dayNum && !el.classList.contains('other-month') && !el.classList.contains('disabled');
            });
            if (selected) {
                selected.classList.add('selected');
            }

            loadAvailability();
        }

        document.getElementById('prevMonth').addEventListener('click', function() {
            currentDate.setMonth(currentDate.getMonth() - 1);
            renderCalendar(currentDate);
        });

        document.getElementById('nextMonth').addEventListener('click', function() {
            currentDate.setMonth(currentDate.getMonth() + 1);
            renderCalendar(currentDate);
        });

        renderCalendar(currentDate);
        if (selectedDate) loadAvailability();

        window.selectDate = selectDate;
    }

    function money(cents) { return (cents / 100).toFixed(2); }

    function domicilioLocation() {
        const value = id => document.getElementById(id)?.value.trim() || '';
        return {locality:value('domLocality'), zone:value('domZone'), street:value('domStreet'),
            reference:value('domReference'), floor:value('domFloor'), instructions:value('domInstructions'),
            latitude:value('domLat'), longitude:value('domLon')};
    }

    async function loadSavedAddresses() {
        const select = document.getElementById('domSavedAddress');
        if (!select) return;
        const response = await fetch('/b/' + encodeURIComponent(getSlug()) + '/cliente/domicilios', {
            credentials: 'same-origin'
        });
        if (!response.ok) return;
        const result = await response.json();
        if (!result.success) return;
        document.getElementById('domSavedControls').hidden = false;
        select.replaceChildren(new Option('Ingresar otro domicilio sin guardar', ''));
        for (const address of result.addresses || []) {
            const option = document.createElement('option');
            option.value = String(address.id);
            option.textContent = address.label + (address.is_default ? ' (predeterminado)' : '');
            option.dataset.location = JSON.stringify(address.location);
            select.appendChild(option);
        }
        select.addEventListener('change', () => {
            if (!select.value) return;
            const location = JSON.parse(select.selectedOptions[0].dataset.location);
            for (const [key, id] of Object.entries({locality:'domLocality',zone:'domZone',street:'domStreet',
                reference:'domReference',floor:'domFloor',instructions:'domInstructions',latitude:'domLat',longitude:'domLon'})) {
                document.getElementById(id).value = location[key] || '';
            }
            form.domicilioQuote = null;
        });
    }

    function savedAddressCsrf() {
        const entry = document.cookie.split('; ').find(part => part.startsWith('tb_customer_csrf='));
        return entry ? decodeURIComponent(entry.split('=')[1]) : '';
    }

    function updateDomicilioModes() {
        const cfg = window.DOMICILIO_PUBLIC || {};
        const entry = (cfg.services || []).find(item => item.name === form.servicio);
        const panel = document.getElementById('domicilioOptions');
        if (!panel) return;
        const mode = entry?.mode || 'local';
        panel.hidden = mode === 'local';
        panel.querySelector('[value="local"]').parentElement.hidden = mode === 'domicilio';
        panel.querySelector('[value="domicilio"]').parentElement.hidden = mode === 'local';
        const requested = new URLSearchParams(window.location.search).get('modalidad');
        form.modality = mode === 'domicilio' || (mode === 'ambas' && requested === 'domicilio')
            ? 'domicilio' : 'local';
        panel.querySelector('[value="' + form.modality + '"]').checked = true;
        document.getElementById('domicilioAddress').hidden = form.modality !== 'domicilio';
        const technicalPanel = document.getElementById('domTechnicalPanel');
        const technicalControl = document.getElementById('domTechnicalVisit');
        const technicalFee = document.getElementById('domTechnicalFee');
        const technicalConfig = entry?.technical_visit;
        if (technicalPanel && technicalControl) {
            technicalPanel.hidden = form.modality !== 'domicilio' || !technicalConfig?.enabled;
            if (!technicalConfig?.enabled) {
                technicalControl.checked = false;
                form.technicalVisit = false;
            }
            if (technicalFee && technicalConfig?.enabled) {
                technicalFee.textContent = 'Tarifa de diagnóstico: ' + money(technicalConfig.visit_fee_cents) + ' ' + technicalConfig.currency;
            }
        }
        const prep = document.getElementById('domPreparation');
        const prepItems = document.getElementById('domPreparationItems');
        if (prep && prepItems) {
            prepItems.replaceChildren();
            const instructions = form.modality === 'domicilio' ? (entry?.preparation_instructions || []) : [];
            prep.hidden = !instructions.length;
            instructions.forEach((instruction, index) => {
                const label = document.createElement('label');
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.setAttribute('aria-label', instruction);
                checkbox.dataset.preparation = String(index);
                label.append(checkbox, document.createTextNode(' ' + instruction));
                prepItems.append(label);
            });
        }
        const groupPanel = document.getElementById('domGroupPanel');
        const groupCount = document.getElementById('domGroupCount');
        if (groupPanel && groupCount) {
            const groupCfg = cfg.group_booking || {};
            groupPanel.hidden = form.modality !== 'domicilio' || !groupCfg.enabled || form.technicalVisit;
            const prior = Number.parseInt(groupCount.value || '1', 10);
            groupCount.replaceChildren(new Option('Solo mi turno', '1'));
            const max = Math.min(10, Number.parseInt(groupCfg.max_participants || '5', 10));
            for (let count = 2; count <= max; count++) groupCount.appendChild(new Option(String(count) + ' participantes', String(count)));
            groupCount.value = String(Math.min(prior, max));
            renderGroupServices();
        }
        form.domicilioQuote = null;
        form.resourceId = null;
    }

    function renderGroupServices() {
        const cfg = window.DOMICILIO_PUBLIC || {};
        const count = Number.parseInt(document.getElementById('domGroupCount')?.value || '1', 10);
        const holder = document.getElementById('domGroupServices');
        if (!holder) return;
        holder.replaceChildren();
        form.groupServices = null;
        if (count < 2) return;
        for (let index = 0; index < count; index++) {
            const label = document.createElement('label');
            label.textContent = 'Servicio de participante ' + (index + 1);
            const select = document.createElement('select');
            select.dataset.groupService = String(index);
            (cfg.services || []).filter(item => item.mode === 'domicilio' || item.mode === 'ambas').forEach(item => {
                select.appendChild(new Option(item.name, item.name));
            });
            if (index === 0 && form.servicio) select.value = form.servicio;
            select.addEventListener('change', () => { form.domicilioQuote = null; form.groupServices = currentGroupServices(); });
            label.appendChild(select);
            holder.appendChild(label);
        }
        form.groupServices = currentGroupServices();
    }

    function currentGroupServices() {
        if (form.technicalVisit) return null;
        const selects = Array.from(document.querySelectorAll('[data-group-service]'));
        return selects.length > 1 ? selects.map(select => select.value) : null;
    }

    document.addEventListener('DOMContentLoaded', function() {
        loadSavedAddresses().catch(() => {});
        document.getElementById('domSaveAddress')?.addEventListener('click', async () => {
            const status = document.getElementById('domSavedStatus');
            const label = document.getElementById('domSavedLabel').value.trim();
            if (!document.getElementById('domSaveConsent').checked) {
                status.textContent = 'Aceptá guardar el domicilio antes de continuar.';
                return;
            }
            const response = await fetch('/b/' + encodeURIComponent(getSlug()) + '/cliente/domicilios', {
                method: 'POST', credentials: 'same-origin', headers: {'Content-Type':'application/json',
                    'X-Customer-CSRF': savedAddressCsrf()},
                body: JSON.stringify({label, location: domicilioLocation(), consent_to_save: true})
            });
            const result = await response.json();
            status.textContent = result.success ? 'Domicilio guardado.' : (result.error || 'No se pudo guardar.');
            if (result.success) loadSavedAddresses().catch(() => {});
        });
        for (const [button, method, payload] of [
            ['domUpdateAddress', 'PUT', () => ({label:document.getElementById('domSavedLabel').value.trim(),
                location:domicilioLocation(), consent_to_save:document.getElementById('domSaveConsent').checked})],
            ['domDefaultAddress', 'PUT', () => ({make_default:true})],
            ['domDeleteAddress', 'DELETE', () => null]
        ]) document.getElementById(button)?.addEventListener('click', async () => {
            const selected = document.getElementById('domSavedAddress').value;
            const status = document.getElementById('domSavedStatus');
            if (!selected) { status.textContent = 'Seleccioná un domicilio guardado.'; return; }
            const response = await fetch('/b/' + encodeURIComponent(getSlug()) + '/cliente/domicilios/' + selected, {
                method, credentials:'same-origin', headers:{'Content-Type':'application/json',
                    'X-Customer-CSRF':savedAddressCsrf()}, body:payload() ? JSON.stringify(payload()) : undefined
            });
            const result = await response.json();
            status.textContent = result.success ? 'Domicilios actualizados.' : (result.error || 'No se pudo completar.');
            if (result.success) loadSavedAddresses().catch(() => {});
        });
        const cfg = window.DOMICILIO_PUBLIC || {};
        const zones = document.getElementById('domZone');
        (cfg.zones || []).forEach(zone => {
            const option = document.createElement('option');
            option.value = zone.name;
            option.textContent = zone.locality + ' · ' + zone.name;
            option.dataset.locality = zone.locality;
            zones.appendChild(option);
        });
        const resources = document.getElementById('domResource');
        (cfg.resources || []).forEach(resource => {
            const option = document.createElement('option');
            option.value = resource.resource_id;
            option.textContent = resource.name;
            resources.appendChild(option);
        });
        zones.addEventListener('change', () => {
            const chosen = zones.selectedOptions[0];
            if (chosen?.dataset.locality) document.getElementById('domLocality').value = chosen.dataset.locality;
        });
        document.querySelectorAll('[name="booking_modality"]').forEach(input => input.addEventListener('change', () => {
            form.modality = input.value;
            form.domicilioQuote = null;
            form.resourceId = null;
            form.hora = null;
            document.getElementById('domicilioAddress').hidden = input.value !== 'domicilio';
            const serviceConfig = (window.DOMICILIO_PUBLIC?.services || []).find(
                item => item.name === form.servicio
            );
            const technicalConfig = serviceConfig?.technical_visit;
            const technicalPanel = document.getElementById('domTechnicalPanel');
            if (technicalPanel) technicalPanel.hidden = input.value !== 'domicilio' || !technicalConfig?.enabled;
            if (input.value !== 'domicilio') {
                form.technicalVisit = false;
                const technicalControl = document.getElementById('domTechnicalVisit');
                const problemDescription = document.getElementById('domTechnicalDescription');
                if (technicalControl) technicalControl.checked = false;
                if (problemDescription) problemDescription.required = false;
            }
            const groupPanel = document.getElementById('domGroupPanel');
            if (groupPanel) groupPanel.hidden = input.value !== 'domicilio'
                || !window.DOMICILIO_PUBLIC?.group_booking?.enabled || form.technicalVisit;
            loadAvailability();
        }));
        document.getElementById('domTechnicalVisit')?.addEventListener('change', event => {
            form.technicalVisit = Boolean(event.currentTarget.checked);
            const problemDescription = document.getElementById('domTechnicalDescription');
            if (problemDescription) problemDescription.required = form.technicalVisit;
            form.domicilioQuote = null;
            const panel = document.getElementById('domGroupPanel');
            if (panel) panel.hidden = form.technicalVisit || form.modality !== 'domicilio' || !cfg.group_booking?.enabled;
            if (!form.technicalVisit) renderGroupServices();
            else form.groupServices = null;
            loadAvailability();
        });
        document.getElementById('domicilioAddress')?.addEventListener('input', () => { form.domicilioQuote = null; });
        resources.addEventListener('change', () => { form.resourceId = resources.value || null; loadAvailability(); });
        document.getElementById('domCheckCoverage')?.addEventListener('click', async () => {
            const status = document.getElementById('domQuote');
            try {
                const response = await fetch('/b/' + getSlug() + '/api/domicilio/quote', {
                    method:'POST', headers:{'Content-Type':'application/json'}, credentials:'same-origin',
                    body:JSON.stringify({service:form.servicio, group_services:currentGroupServices(),
                        technical_visit:form.technicalVisit, location:domicilioLocation()})
                });
                const data = await response.json();
                if (!data.success) throw new Error(data.error || 'Zona fuera de cobertura.');
                form.domicilioQuote = data;
                status.textContent = 'Servicio ' + money(data.service_cents) + ' + traslado ' +
                    money(data.travel_cents) + ' = total ' + money(data.total_cents) + ' ' + data.currency;
                if (data.distance_quote) {
                    const detail = data.distance_quote;
                    status.textContent += detail.billed
                        ? ' · Base ' + money(detail.base_fee_cents) + ' + distancia ' + money(detail.distance_fee_cents) +
                            ' (' + (detail.distance_meters / 1000).toFixed(3) + ' km)'
                        : ' · Respaldo aplicado: ' + detail.fallback_policy + ' (estimación ' + detail.estimation_source + ' no facturable)';
                }
                const groupSummary = document.getElementById('domGroupSummary');
                if (groupSummary) groupSummary.textContent = data.participant_count > 1
                    ? data.participant_count + ' participantes · ' + data.duration_minutes + ' minutos consecutivos · total ' + money(data.total_cents) + ' ' + data.currency
                    : 'Los servicios se atienden consecutivamente con un profesional.';
                loadAvailability();
            } catch (error) { form.domicilioQuote = null; status.textContent = error.message; }
        });
        document.getElementById('domGroupCount')?.addEventListener('change', () => {
            renderGroupServices();
            form.domicilioQuote = null;
            form.hora = null;
            loadAvailability();
        });
        document.getElementById('domGps')?.addEventListener('click', () => {
            const status = document.getElementById('domGpsStatus');
            if (!navigator.geolocation) { status.textContent = 'GPS no disponible. Usá la dirección manual.'; return; }
            navigator.geolocation.getCurrentPosition(position => {
                document.getElementById('domLat').value = position.coords.latitude;
                document.getElementById('domLon').value = position.coords.longitude;
                status.textContent = position.coords.accuracy > 200
                    ? 'Precisión baja. Revisá las coordenadas o usá la dirección manual.'
                    : 'Revisá las coordenadas obtenidas antes de continuar.';
            }, error => { status.textContent = error.code === 1 ? 'Permiso denegado. Usá la dirección manual.' : 'No se obtuvo GPS. Usá la dirección manual.'; },
            {enableHighAccuracy:true, timeout:10000, maximumAge:0});
        });
        document.getElementById('domGpsClear')?.addEventListener('click', () => {
            document.getElementById('domLat').value = '';
            document.getElementById('domLon').value = '';
            document.getElementById('domGpsStatus').textContent = 'GPS retirado. Usá la dirección manual.';
        });
        initFormFromPage();
        setupFormValidation();
        setupOtp();

        const currentStep = Number.parseInt(typeof CURRENT_STEP !== 'undefined' ? CURRENT_STEP : '1');
        if (currentStep && currentStep > 1) {
            showStep(currentStep);

            if (currentStep === 2) {
                initCalendar();
            }

            if (currentStep === 3) {
                initCalendar();
            }
        }

        if (typeof CURRENT_STEP !== 'undefined' && CURRENT_STEP === 1) {
            const services = document.querySelectorAll('.service-option');
            if (services.length > 0) {
                services[0].click();
            }
        }
    });

    window.nextStep = nextStep;
    window.prevStep = prevStep;
    window.goBack = goBack;
    window.selectService = selectService;
    window.submitReservation = submitReservation;

})();
