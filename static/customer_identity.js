/* Customer bearer credentials remain HttpOnly; this script only reads the bound CSRF nonce. */
(function () {
  'use strict';
  const root = document.querySelector('[data-customer-root]');
  if (!root) return;
  const base = root.dataset.customerRoot;
  let identity = null;
  let confirmation = null;
  let challenge = null;
  let identityRequest = 0;
  let appointmentsRequest = 0;
  let statusRevision = 0;
  const csrf = () => {
    const row = document.cookie.split('; ').find(value => value.startsWith('tb_customer_csrf='));
    return row ? decodeURIComponent(row.substring(row.indexOf('=') + 1)) : '';
  };
  window.customerIdentityHeaders = () => ({'X-Customer-CSRF': csrf()});
  window.customerIdentityAuthenticated = () => Boolean(identity && identity.authenticated);
  function status(text) {
    const node = document.querySelector('[data-customer-status]:not([hidden])') || root.querySelector('[data-customer-greeting]');
    if (node) {
      statusRevision += 1;
      node.textContent = text;
    }
  }
  function clearStatus() {
    const node = document.querySelector('[data-customer-status]');
    if (node) {
      statusRevision += 1;
      node.textContent = '';
    }
  }
  function statusIfUnchanged(revision, text) {
    if (revision === statusRevision) status(text);
  }
  async function request(path, data) {
    const response = await fetch(base + path, {method: data ? 'POST' : 'GET', credentials:'same-origin', cache:'no-store', headers:{'Content-Type':'application/json',...window.customerIdentityHeaders()}, ...(data ? {body:JSON.stringify(data)} : {})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'No pudimos completar la operación. Verificá nuevamente tu identidad.');
    return result;
  }
  function button(text, action) {
    const node = document.createElement('button');node.type='button';node.textContent=text;node.className='customer-button customer-button-secondary';
    node.addEventListener('click',()=>Promise.resolve(action()).catch(error=>status(error.message)));
    return node;
  }
  async function prepare(data) {
    confirmation = null;
    const result = await request('/operacion',data);
    confirmation = result.confirmation;
    document.querySelector('[data-customer-confirmation]').hidden=false;
    document.querySelector('[data-customer-confirmation-text]').textContent = data.operation === 'cancel' ? '¿Querés cancelar este turno?' : '¿Querés reprogramar este turno al horario seleccionado?';
    document.querySelector('[data-customer-confirm]').focus();
  }
  async function showAppointments(identityRequestId) {
    const list = document.querySelector('[data-customer-appointments]');
    if (!list) return;
    const history = document.querySelector('[data-customer-history]');
    const requestId = ++appointmentsRequest;
    const isCurrent = () =>
      requestId === appointmentsRequest &&
      (identityRequestId === undefined || identityRequestId === identityRequest);
    let result;
    try {
      result = await request('/turnos');
    } catch (error) {
      if (!isCurrent()) return;
      throw error;
    }
    if (!isCurrent()) return;
    list.replaceChildren();history.replaceChildren();
    const labels = {confirmed:'Confirmado', cancelled:'Cancelado', completed:'Completado', no_show:'No asistió'};
    result.appointments.forEach(item=>{
      const li=document.createElement('li');li.className='customer-card';
      const head=document.createElement('div');head.className='customer-card-head';
      const title=document.createElement('h3');title.textContent=item.service;
      const badge=document.createElement('span');badge.className='customer-badge';badge.dataset.status=item.status;badge.textContent=labels[item.status] || 'Estado actualizado';
      head.append(title,badge);
      const when=document.createElement('time');when.dateTime=`${item.date}T${item.time}`;
      when.textContent=new Intl.DateTimeFormat('es-AR',{dateStyle:'full'}).format(new Date(`${item.date}T12:00:00`))+` · ${item.time} a ${item.end}`;
      li.append(head,when);
      if (item.group_booking) {
        const group=document.createElement('section');group.className='customer-panel';group.setAttribute('aria-label','Detalle de reserva grupal');
        const heading=document.createElement('h4');heading.textContent='Reserva grupal · '+item.group_booking.participant_count+' participantes';group.append(heading);
        const participants=document.createElement('ol');
        item.group_booking.participants.forEach(participant=>{
          const entry=document.createElement('li');entry.textContent=participant.service_name+' · '+participant.start_time+'–'+participant.end_time;participants.append(entry);
        });
        const total=document.createElement('p');total.textContent='Duración '+item.duration+' min · total '+(item.group_booking.total_cents/100).toFixed(2)+' '+item.group_booking.currency;
        group.append(participants,total);li.append(group);
      }
      if (item.preparation_instructions?.length) {
        const preparation=document.createElement('section');preparation.className='customer-panel';preparation.setAttribute('aria-label','Preparación para la visita');
        const heading=document.createElement('h4');heading.textContent='Preparación para la visita';preparation.append(heading);
        item.preparation_instructions.forEach((instruction,index)=>{
          const label=document.createElement('label');label.className='preparation-item';
          const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.setAttribute('aria-label',instruction);checkbox.dataset.preparation=String(index);
          label.append(checkbox,document.createTextNode(' '+instruction));preparation.append(label);
        });
        li.append(preparation);
      }
      const visit=item.visit_confirmation;
      if (visit) {
        const section=document.createElement('section');section.className='customer-panel';section.dataset.visitConfirmation=String(item.id);
        const summary=document.createElement('p');summary.setAttribute('role','status');
        summary.textContent=visit.status==='confirmed' ? 'Asistencia confirmada para esta visita.' : 'Esta visita requiere confirmación previa. Si no respondés, tu reserva se conserva.';
        section.append(summary);
        if (visit.status==='confirmed' && visit.responded_at) {
          const recorded=document.createElement('p');recorded.textContent='Confirmación registrada: '+new Intl.DateTimeFormat('es-AR',{dateStyle:'short',timeStyle:'short'}).format(new Date(visit.responded_at));section.append(recorded);
        }
        if (visit.status==='pending') {
          const confirmVisit=button('Confirmar asistencia',async()=>{
            confirmVisit.disabled=true;
            try {await request(`/turnos/${item.id}/confirmacion-visita`,{});await showAppointments();status('Asistencia confirmada. Tu reserva se conserva.');}
            finally {confirmVisit.disabled=false;}
          });
          section.append(confirmVisit);
        }
        li.append(section);
      }
      const technical = item.technical_visit;
      if (technical) {
        const section=document.createElement('section');section.className='customer-panel';section.setAttribute('aria-label','Visita técnica y presupuestos');
        const heading=document.createElement('h4');heading.textContent='Visita técnica · '+technical.status;section.append(heading);
        const problem=document.createElement('p');problem.textContent='Problema informado: '+technical.problem_description;section.append(problem);
        const fee=document.createElement('p');fee.textContent='Tarifa de diagnóstico: '+(technical.visit_fee_cents/100).toFixed(2)+' '+technical.currency;section.append(fee);
        (technical.estimates||[]).forEach(estimate=>{
          const card=document.createElement('article');card.className='customer-panel';
          const title=document.createElement('h5');title.textContent='Presupuesto versión '+estimate.version+' · '+estimate.status;card.append(title);
          const description=document.createElement('p');description.textContent=estimate.work_description;card.append(description);
          const lines=document.createElement('ul');(estimate.items||[]).forEach(line=>{const row=document.createElement('li');row.textContent=line.description+' · '+line.quantity+' × '+(line.unit_cents/100).toFixed(2)+' = '+(line.total_cents/100).toFixed(2)+' '+estimate.currency;lines.append(row);});card.append(lines);
          const total=document.createElement('p');total.textContent='Mano de obra '+(estimate.labor_cents/100).toFixed(2)+' · materiales '+(estimate.materials_cents/100).toFixed(2)+' · total '+(estimate.total_cents/100).toFixed(2)+' '+estimate.currency;card.append(total);
          const validity=document.createElement('p');validity.textContent='Válido hasta '+estimate.valid_until+' · ejecución estimada '+estimate.execution_duration_minutes+' min';card.append(validity);
          if (estimate.observations) {const note=document.createElement('p');note.textContent='Observaciones: '+estimate.observations;card.append(note);}
          if (estimate.status==='pending'||estimate.status==='clarification') {
            const accept=button('Aceptar presupuesto',async()=>{await request(`/turnos/${item.id}/presupuesto`,{estimate_id:estimate.id,action:'accept'});await showAppointments();status('Presupuesto aceptado. No se creó una reserva ni un cobro.');});
            const reject=button('Rechazar presupuesto',async()=>{await request(`/turnos/${item.id}/presupuesto`,{estimate_id:estimate.id,action:'reject'});await showAppointments();status('Presupuesto rechazado.');});
            const clarification=document.createElement('textarea');clarification.maxLength=1000;clarification.setAttribute('aria-label','Aclaración del presupuesto');clarification.placeholder='Escribí qué necesitás aclarar';
            const ask=button('Solicitar aclaración',async()=>{await request(`/turnos/${item.id}/presupuesto`,{estimate_id:estimate.id,action:'clarify',clarification:clarification.value});await showAppointments();status('Aclaración enviada al comercio.');});
            card.append(accept,reject,clarification,ask);
          }
          section.append(card);
        });
        if (technical.execution) {
          const booked=document.createElement('p');booked.setAttribute('role','status');
          booked.textContent='Ejecución reservada: '+technical.execution.appointment_date+' · '+technical.execution.appointment_time;
          section.append(booked);
        } else if (technical.status==='estimate_accepted'&&technical.estimates?.[0]?.status==='accepted') {
          const accepted=technical.estimates[0];
          const dateLabel=document.createElement('label');dateLabel.textContent='Fecha para ejecutar el trabajo';
          const date=document.createElement('input');date.type='date';date.min=new Date().toLocaleDateString('en-CA');dateLabel.append(date);
          const timeLabel=document.createElement('label');timeLabel.textContent='Horario disponible';
          const time=document.createElement('select');time.disabled=true;time.setAttribute('aria-label','Horario disponible');timeLabel.append(time);
          date.addEventListener('change',async()=>{
            time.replaceChildren();time.disabled=true;
            if(!date.value)return;
            try {
              const slots=await request(`/turnos/${item.id}/horarios?date=${encodeURIComponent(date.value)}`);
              (slots.times||[]).forEach(value=>time.append(new Option(value,value)));
              time.disabled=!slots.times?.length;
            } catch(error) {status(error.message);}
          });
          const reserve=button('Reservar ejecución',async()=>{
            reserve.disabled=true;
            try {
              await request(`/turnos/${item.id}/presupuesto/ejecutar`,{
                estimate_id:accepted.id,date:date.value,time:time.value,idempotency_key:window.crypto.randomUUID()
              });
              await showAppointments();status('Ejecución reservada. La aceptación previa no generó un cobro.');
            } finally {reserve.disabled=false;}
          });
          section.append(dateLabel,timeLabel,reserve);
        }
        li.append(section);
      }
      const upcoming=item.status==='confirmed' && new Date(`${item.date}T${item.time}:00`)>=new Date();
      if (upcoming) {
        const actions=document.createElement('div');actions.className='customer-actions';
        const cancel=button('Cancelar turno',()=>prepare({operation:'cancel',appointment_id:item.id}));cancel.className='customer-button customer-button-danger';actions.append(cancel);li.append(actions);
        const controls=document.createElement('div');controls.className='customer-reschedule';
        const dateLabel=document.createElement('label');dateLabel.textContent='Nueva fecha';
        const date=document.createElement('input');date.type='date';date.min=new Date().toLocaleDateString('en-CA');dateLabel.append(date);
        const timeLabel=document.createElement('label');timeLabel.textContent='Horarios disponibles';
        const times=document.createElement('select');times.setAttribute('aria-label','Horarios disponibles');times.disabled=true;
        const placeholder=document.createElement('option');placeholder.value='';placeholder.textContent='Elegí una fecha';times.append(placeholder);timeLabel.append(times);
        date.addEventListener('change',async()=>{
          times.replaceChildren();times.disabled=true;
          if (!date.value) return;
          const loading=document.createElement('option');loading.value='';loading.textContent='Consultando horarios…';times.append(loading);
          try {
            const available=await request(`/turnos/${item.id}/horarios?date=${encodeURIComponent(date.value)}`);
            times.replaceChildren();
            const first=document.createElement('option');first.value='';first.textContent=available.times.length?'Elegí un horario':'No hay horarios disponibles';times.append(first);
            available.times.forEach(value=>{const option=document.createElement('option');option.value=value;option.textContent=value;times.append(option);});
            times.disabled=!available.times.length;
          } catch(error) {times.replaceChildren();status(error.message);}
        });
        const move=button('Reprogramar',()=>{
          if (!date.value || !times.value) {status('Elegí una fecha y un horario disponible.');return;}
          return prepare({operation:'reschedule',appointment_id:item.id,date:date.value,time:times.value});
        });move.className='customer-button customer-button-secondary';
        controls.append(dateLabel,timeLabel,move);li.append(controls);list.append(li);
      } else {history.append(li);}
    });
    if (!list.children.length) {const empty=document.createElement('li');empty.className='customer-empty';empty.textContent='Todavía no tenés próximos turnos en este comercio.';list.append(empty);}
    if (!history.children.length) {const empty=document.createElement('li');empty.className='customer-empty';empty.textContent='Tu historial aparecerá acá.';history.append(empty);}
  }
  async function refresh() {
    const requestId = ++identityRequest;
    let refreshedIdentity;
    try {
      refreshedIdentity = await request('/identidad');
    } catch (error) {
      if (requestId !== identityRequest) return;
      throw error;
    }
    if (requestId !== identityRequest) return;
    identity = refreshedIdentity;
    if (identity.authenticated) clearStatus();
    root.querySelector('[data-customer-anonymous]').hidden=identity.authenticated;
    root.querySelector('[data-customer-authenticated]').hidden=!identity.authenticated;
    document.querySelectorAll('[data-customer-private]').forEach(node=>node.hidden=!identity.authenticated);
    const login=document.querySelector('[data-customer-login]');if(login)login.hidden=identity.authenticated;
    if (!identity.authenticated) return;
    document.querySelectorAll('input[name="customer_csrf"]').forEach(input => {input.value=csrf();});
    root.querySelector('[data-customer-greeting]').textContent=`Hola${identity.name ? ', '+identity.name : ''}. Estás usando tu identidad verificada.`;
    for (const [id,key] of [['nombre','name'],['telefono','phone'],['email','email']]) {
      const input=document.getElementById(id);if(input && identity[key]) {input.value=identity[key];if(key!=='name')input.readOnly=true;input.dispatchEvent(new Event('input',{bubbles:true}));}
    }
    const otp=document.getElementById('otpBox');if(otp)otp.hidden=true;
    root.querySelector('[data-customer-consent]').hidden=!identity.consent_required;
    const devices=document.querySelector('[data-customer-devices]');
    if(devices) {
      devices.replaceChildren();identity.devices.forEach(device=>{const li=document.createElement('li');li.textContent=`${device.label} · ${device.shared?'Compartido':'Personal'}${device.current?' · Este dispositivo':''}`;li.append(button('Olvidar dispositivo',async()=>{await request('/sesion',{action:'revoke_device',device_id:device.id});await refresh();}));devices.append(li);});
    }
    try {
      await showAppointments(requestId);
    } catch (error) {
      if (requestId !== identityRequest) return;
      throw error;
    }
    if (requestId !== identityRequest) return;
    if (identity.rotation_due) {
      try {
        await request('/sesion',{action:'rotate'});
        if (requestId === identityRequest) identity.rotation_due=false;
      } catch (error) {
        if (requestId !== identityRequest) return;
        throw error;
      }
    }
  }
  window.refreshCustomerIdentity=refresh;
  root.querySelector('[data-customer-consent-check]').addEventListener('change',async event=>{
    if (!event.target.checked) return;
    try {await request('/sesion',{action:'consent',granted:true});identity.consent_required=false;} catch(error){event.target.checked=false;status(error.message);}
  });
  document.querySelectorAll('[data-customer-session-action]').forEach(node=>node.addEventListener('click',async()=>{
    try {await request('/sesion',{action:node.dataset.customerSessionAction});location.reload();}catch(error){status(error.message);}
  }));
  const form=document.querySelector('[data-customer-login]');
  if(form) {
    document.querySelector('[data-customer-request]').addEventListener('click',async()=>{
      try {
        const response=await fetch(base.replace('/cliente','')+'/api/verify/request',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({csrf_token:form.elements.csrf_token.value,channel:form.elements.channel.value,destination:form.elements.destination.value,purpose:'booking'})});
        const data=await response.json();if(!response.ok)throw new Error(data.error);challenge=data.verification_id;status('Código enviado. Revisá el canal elegido.');
      } catch(error){status(error.message);}
    });
    form.addEventListener('submit',async event=>{
      event.preventDefault();if(!form.reportValidity())return;
      const revision = statusRevision;
      let refreshRevision = null;
      try {
        const response=await fetch(base.replace('/cliente','')+'/api/verify/confirm',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({csrf_token:form.elements.csrf_token.value,verification_id:challenge,code:form.elements.code.value,purpose:'booking',consent_granted:form.elements.consent.checked,remember_device:document.getElementById('rememberCustomerDevice').checked,display_name:form.elements.display_name.value})});
        const data=await response.json();if(!response.ok)throw new Error(data.error);clearStatus();refreshRevision=statusRevision;await refresh();
      } catch(error){
        if (refreshRevision === null) statusIfUnchanged(revision,error.message);
        else status(error.message);
      }
    });
  }
  document.querySelector('[data-customer-confirm]')?.addEventListener('click',async()=>{
    if (!confirmation) return;
    const nonce=confirmation;confirmation=null;
    const panel=document.querySelector('[data-customer-confirmation]');
    try {await request('/operacion',{confirm:true,confirmation:nonce});panel.hidden=true;await showAppointments();status('Operación confirmada.');}
    catch(error){panel.hidden=true;status(error.message);}
  });
  document.querySelector('[data-customer-dismiss]')?.addEventListener('click',()=>{confirmation=null;document.querySelector('[data-customer-confirmation]').hidden=true;});
  refresh().catch(error=>status(error.message));
}());
