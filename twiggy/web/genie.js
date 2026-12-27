'use strict';
const $ = selector => document.querySelector(selector);
const profile = $('#profile'), modal = $('dialog'), message = $('#message');
const money = value => '₹' + value.toLocaleString('en-IN');
const empty = {items: [], total: 0};
let settings = Object.fromEntries(new FormData(profile));
let token, busy = false, cart = empty, timer, recent = false, uncertain = false;

function element(tag, text, style = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = style;
  return node;
}

function action(label, ask, style) {
  const button = element('button', label, style);
  button.dataset.ask = ask;
  button.disabled = busy;
  return button;
}

function showPrefs() {
  const diet = profile.elements.diet.selectedOptions[0].text;
  $('#prefs').textContent = ['Bengaluru', diet, money(+settings.budget),
    settings.allergens.trim() ? 'Avoid ' + settings.allergens : 'No exclusions'].join(' · ');
}

function draw(data, optimistic = false) {
  const area = $('#cart');
  area.replaceChildren();
  const count = data.items.reduce((sum, item) => sum + item.quantity, 0);
  $('#count').textContent = count + (count === 1 ? ' item' : ' items');
  $('#amount').textContent = money(data.total);
  $('#jump').textContent = 'Cart · ' + money(data.total);
  if (!count) {
    area.append($('#empty').content.cloneNode(true));
    if (recent) area.querySelector('strong').textContent = 'Order placed';
  }
  for (const item of data.items) {
    const row = element('div', '', 'row');
    row.append(element('strong', item.name), element('strong', money(item.price * item.quantity), 'price'));
    area.append(row);
    const edit = element('div', '', 'row');
    edit.append(element('span', item.quantity + ' × ' + money(item.price)));
    if (data.items.length === 1) {
      for (const delta of [-1, 1]) {
        const qty = item.quantity + delta;
        const button = action(delta < 0 ? '−' : '+', 'make it ' + qty);
        button.setAttribute('aria-label', delta < 0 ? 'Decrease quantity' : 'Increase quantity');
        button.dataset.qty = qty;
        button.dataset.bound = String(qty < 1 || qty > 30);
        edit.append(button);
      }
    }
    area.append(edit);
  }
  if (data.eta) area.append(element('p', 'Estimated delivery · ' + data.eta + ' min'));
  if (optimistic) $('#status').textContent = 'Checking the new quantity…';
}

function controls(active) {
  busy = active;
  for (const button of document.querySelectorAll('button')) {
    button.disabled = active || button.dataset.bound === 'true' ||
      (button.id === 'preview' && !cart.items.length);
  }
  message.readOnly = active;
  $('#loading').hidden = !active || modal.open;
  $('#cart').setAttribute('aria-busy', String(active));
}

function line(text, kind = 'reply') {
  $('#log').append(element('p', text, kind));
  $('#thread').scrollTop = $('#thread').scrollHeight;
}

async function start(p) {
  const response = await fetch('/api/eval/token', {
    signal: AbortSignal.timeout(15000), method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({city:'Bengaluru', budget:+p.budget, diet:p.diet,
      allergens:p.allergens.split(',').map(x => x.trim()).filter(Boolean)})
  });
  if (!response.ok) throw Error();
  token = (await response.json()).token;
  if (!modal.open) return;
  settings = p;
  recent = uncertain = false;
  resetActions();
  $('#log').replaceChildren();
  $('#welcome').hidden = false;
  cart = empty;
  draw(cart);
  showPrefs();
}

$('#settings').onclick = () => {
  for (const [key,value] of Object.entries(settings)) profile.elements[key].value = value;
  $('#issue').textContent = '';
  modal.showModal();
};
$('#close').onclick = () => modal.close();
modal.oncancel = event => { if (busy) event.preventDefault(); };
profile.onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  controls(true);
  $('#issue').textContent = 'Starting demo…';
  try {
    await start(Object.fromEntries(new FormData(profile)));
    message.value = '';
    modal.close();
  } catch {
    $('#issue').textContent = 'Could not start a demo. Check your preferences or try again later.';
  } finally {
    controls(false);
    if (!modal.open) message.focus();
  }
};

function resetActions() {
  clearTimeout(timer);
  $('#actions').replaceChildren();
  $('#status').textContent = 'No payment will be taken.';
}

function approve(data) {
  const ttl = data.expires * 1000 - Date.now();
  const expire = () => {
    resetActions();
    $('#status').textContent = 'Preview expired. Review the cart again.';
    $('#actions').append(action('Get fresh preview', 'preview'));
  };
  if (ttl <= 0) return expire();
  timer = setTimeout(expire, ttl);
  $('#actions').append(action((data.again ? 'Confirm again · ' : 'Yes, order · ') + money(cart.total),
    'yes', 'primary'), action('No, keep cart', 'no'));
  $('#status').textContent = data.again ? 'Above ₹2,000. Confirm once more.' : 'Waiting for your approval in chat.';
}

async function* stream(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  while (true) {
    const {done,value} = await reader.read();
    if (done) break;
    const rows = (buffer + value).split('\n');
    buffer = rows.pop();
    for (const row of rows) if (row.trim()) yield JSON.parse(row);
  }
  if (buffer.trim()) yield JSON.parse(buffer);
}

async function send(text, qty) {
  if (busy || !text) return;
  resetActions();
  $('#welcome').hidden = true;
  $('#activity').textContent = 'Checking your request…';
  controls(true);
  line(text, 'me');
  if (qty) {
    const item = {...cart.items[0], quantity:qty};
    draw({items:[item],total:item.price * qty}, true);
  }
  let approval, reply, received = false, changed = false;
  const previous = cart.total;
  try {
    if (!token) await start(settings);
    const response = await fetch('/api/genie', {
      signal:AbortSignal.timeout(240000), method:'POST',
      headers:{Authorization:'Bearer ' + token,'Content-Type':'application/json'},
      body:JSON.stringify({message:text,destination:{lat:+settings.lat,lon:+settings.lon}})
    });
    if (response.status === 401) {
      line('Session expired. Start a new demo in Preferences.', 'error');
      return;
    }
    if (response.status === 429) {
      line('Too many requests. Wait a minute before trying again.', 'error');
      return;
    }
    if (!response.ok) throw Error();
    for await (const {event,data} of stream(response)) {
      if (event === 'tool') line(data.replaceAll('_',' '), 'tool');
      if (event === 'parser') line(data === 'fallback' ?
        'Provider unavailable. Using built-in rules.' : 'Interpreter · ' + data, 'tool');
      if (event === 'cart') {
        cart = data;
        received = true;
        draw(cart);
      }
      if (event === 'approval') approval = data;
      if (event === 'placed') recent = true;
      if (event === 'reply') {
        reply = data;
        if (data.startsWith('Connection interrupted')) throw Error();
        if (previous && cart.total && cart.total !== previous && !changed) {
          line('Total changed from ' + money(previous) + ' to ' + money(cart.total) + '.');
          changed = true;
        }
        line(data);
      }
    }
    if (!reply) throw Error();
    if (received) uncertain = false;
    if (approval) approve(approval);
    else if (recent && !cart.items.length) $('#actions').append(action('Track order', 'track order'));
    else if (cart.items.length) $('#actions').append(action('Review cart', 'preview'));
  } catch {
    uncertain = !!token;
    line(token ? 'Connection interrupted. Check order status and refresh your cart before retrying.'
      : 'Demo unavailable. Check your connection and try again.', 'error');
    if (token) $('#actions').append(action('Track order', 'track order'), action('Refresh cart', 'view cart'));
  } finally {
    if (qty) {
      draw(cart);
      if (!approval) $('#status').textContent = 'Check the cart before ordering.';
    }
    if (uncertain) $('#status').textContent = 'Last known cart. Refresh to verify.';
    controls(false);
    message.focus();
    $('#thread').scrollTop = $('#thread').scrollHeight;
  }
}

$('#chat').onsubmit = event => {
  event.preventDefault();
  if (busy) return;
  const text = message.value.trim();
  message.value = '';
  send(text);
};
document.addEventListener('click', event => {
  const button = event.target.closest('[data-ask]');
  if (button && !button.disabled) send(button.dataset.ask, +button.dataset.qty);
});
showPrefs();
draw(cart);
