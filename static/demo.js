(() => {
    const booking = document.querySelector("#demo-booking-form");
    if (booking) {
        const service = booking.querySelector("#demo-service");
        const day = booking.querySelector("#demo-date");
        const resource = booking.querySelector("#demo-resource");
        const time = booking.querySelector("#demo-time");
        const status = booking.querySelector("#demo-slot-status");
        const csrf = booking.querySelector('[name="csrf_token"]').value;
        const loadSlots = async () => {
            time.disabled = true;
            time.replaceChildren(new Option("Buscando disponibilidad…", ""));
            if (!service.value || !day.value) {
                time.replaceChildren(new Option("Elegí servicio y fecha primero", ""));
                return;
            }
            try {
                const url = new URL(booking.dataset.availability || window.location.pathname + "/disponibilidad", window.location.origin);
                url.searchParams.set("servicio", service.value);
                url.searchParams.set("fecha", day.value);
                const response = await fetch(url, {headers: {"Accept": "application/json", "X-CSRF-Token": csrf}});
                const payload = await response.json();
                const choices = (payload.slots || []).filter((slot) => slot.resource_ids.includes(Number(resource.value)));
                time.replaceChildren(new Option(choices.length ? "Elegí un horario" : "Sin horarios disponibles", ""));
                choices.forEach((slot) => time.add(new Option(slot.time, slot.time)));
                time.disabled = choices.length === 0;
                status.textContent = choices.length ? `${choices.length} horarios disponibles para este recurso.` : "Probá otra fecha o recurso.";
            } catch (_error) {
                time.replaceChildren(new Option("No se pudo cargar la disponibilidad", ""));
                status.textContent = "No se pudo cargar la disponibilidad. Intentá de nuevo.";
            }
        };
        [service, day, resource].forEach((control) => control.addEventListener("change", loadSlots));
    }

    const assistant = document.querySelector("#demo-assistant-form");
    assistant?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const output = document.querySelector("#demo-answer");
        output.textContent = "Preparando respuesta simulada…";
        try {
            const response = await fetch(assistant.action, {method: "POST", body: new FormData(assistant), headers: {"Accept": "application/json"}});
            const payload = await response.json();
            output.textContent = payload.answer || payload.error || "No se pudo responder.";
        } catch (_error) { output.textContent = "No se pudo conectar con la demo."; }
    });

    const createPair = document.querySelector("#demo-pair-create");
    createPair?.addEventListener("click", async () => {
        const output = document.querySelector("#demo-pair-code");
        output.textContent = "Creando código…";
        try {
            const response = await fetch(createPair.dataset.url || "/demo/emparejar", {method: "POST", body: new URLSearchParams({csrf_token: document.querySelector("#demo-pair-form [name=csrf_token]").value}), headers: {"Accept": "application/json"}});
            const payload = await response.json();
            output.textContent = payload.success ? `Código ${payload.code}. Vence en ${Math.ceil(payload.expires_in / 60)} min.` : (payload.error || "No se pudo crear.");
        } catch (_error) { output.textContent = "No se pudo crear el código."; }
    });

    document.querySelector("#demo-pair-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const output = document.querySelector("#demo-pair-status");
        try {
            const response = await fetch(form.action, {method: "POST", body: new FormData(form), headers: {"Accept": "application/json"}});
            const payload = await response.json();
            if (payload.success && payload.redirect) window.location.assign(payload.redirect);
            else output.textContent = payload.error || "No se pudo vincular.";
        } catch (_error) { output.textContent = "No se pudo vincular el dispositivo."; }
    });
})();
