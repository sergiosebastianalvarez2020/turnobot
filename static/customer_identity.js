/* Customer bearer credentials remain HttpOnly; this script only reads the bound CSRF nonce. */
(function () {
  'use strict';
  const root = document.querySelector('[data-customer-root]');
  if (!root) return;
  const base = root.dataset.customerRoot;
  let identity = null;
  let confirmation = null;
  let challenge = null;
  const csrf = () => {
    const row = document.cookie.split('; ').find(value => value.startsWith('tb_customer_csrf='));
    return row ? decodeURIComponent(row.substring(row.indexOf('=') + 1)) : '';
  };
  window.customerIdentityHeaders = () => ({'X-Customer-CSRF': csrf()});
  window.customerIdentityAuthenticated = () => Boolean(identity && identity.authenticated);
  function status(text) {
    const node = document.querySelector('[data-customer-status]') || root.querySelector('[data-customer-greeting]');
    if (node) node.textContent = text;
  }
  async function request(path, data) {
    const response = await fetch(base + path, {method: data ? 'POST' : 'GET', credentials:'same-origin', cache:'no-store', headers:{'Content-Type':'application/json',...window.customerIdentityHeaders()}, ...(data ? {body:JSON.stringify(data)} : {})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'No pudimos completar la operación. Verificá nuevamente tu identidad.');
    return result;
  }
  function button(text, action) {
    const node = document.createElement('button');node.type='button';node.textContent=text;
    node.addEventListener('click',()=>Promise.resolve(action()).catch(error=>status(error.message)));
    return node;
  }
  async function prepare(data) {
    const result = await request('/operacion',data);
    confirmation = result.confirmation;
    document.querySelector('[data-customer-confirmation]').hidden=false;
    document.querySelector('[data-customer-confirmation-text]').textContent = data.operation === 'cancel' ? '¿Querés cancelar este turno?' : '¿Querés reprogramar este turno al horario seleccionado?';
  }
  async function showAppointments() {
    const list = document.querySelector('[data-customer-appointments]');
    if (!list) return;
    const result = await request('/turnos');list.replaceChildren();
    result.appointments.forEach(item=>{
      const li=document.createElement('li');
      li.textContent=`${item.service} · ${item.date} ${item.time} · ${item.status}`;
      if (item.status==='confirmed') {
        li.append(button('Cancelar',()=>prepare({operation:'cancel',appointment_id:item.id})));
        const date=document.createElement('input');date.type='date';date.setAttribute('aria-label','Nueva fecha');
        const time=document.createElement('input');time.type='time';time.setAttribute('aria-label','Nuevo horario');
        li.append(date,time,button('Reprogramar',()=>prepare({operation:'reschedule',appointment_id:item.id,date:date.value,time:time.value})));
      }
      list.append(li);
    });
    if (!result.appointments.length) list.textContent='Todavía no tenés turnos vinculados a esta identidad en este comercio.';
  }
  async function refresh() {
    identity=await request('/identidad');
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
    await showAppointments();
    if (identity.rotation_due) {await request('/sesion',{action:'rotate'});identity.rotation_due=false;}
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
      try {
        const response=await fetch(base.replace('/cliente','')+'/api/verify/confirm',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({csrf_token:form.elements.csrf_token.value,verification_id:challenge,code:form.elements.code.value,purpose:'booking',consent_granted:form.elements.consent.checked,remember_device:document.getElementById('rememberCustomerDevice').checked,display_name:form.elements.display_name.value})});
        const data=await response.json();if(!response.ok)throw new Error(data.error);await refresh();
      } catch(error){status(error.message);}
    });
  }
  document.querySelector('[data-customer-confirm]')?.addEventListener('click',async()=>{
    if (!confirmation) return;
    const nonce=confirmation;confirmation=null;
    try {await request('/operacion',{confirm:true,confirmation:nonce});document.querySelector('[data-customer-confirmation]').hidden=true;await showAppointments();status('Operación confirmada.');}catch(error){status(error.message);}
  });
  document.querySelector('[data-customer-dismiss]')?.addEventListener('click',()=>{confirmation=null;document.querySelector('[data-customer-confirmation]').hidden=true;});
  refresh().catch(error=>status(error.message));
}());
