'use strict';
const $ = selector => document.querySelector(selector);
const profile = $('#profile'), modal = $('dialog'), message = $('#message');
const money = value => '₹' + value.toLocaleString('en-IN');
const empty = {items: [], total: 0};
const CITIES = {
  Bengaluru: {lat: 13.04221, lon: 77.61355},
  Chennai: {lat: 13.06893, lon: 80.27467},
  Delhi: {lat: 28.62248, lon: 77.21457},
  Hyderabad: {lat: 17.38923, lon: 78.48036},
  Mumbai: {lat: 19.05897, lon: 72.87822},
  Pune: {lat: 18.51159, lon: 73.87447},
};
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
  const city = settings.city || 'Bengaluru';
  const diet = profile.elements.diet.selectedOptions[0].text;
  $('#city').textContent = city;
  $('#prefs').textContent = [city, diet, money(+settings.budget),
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
    const single = data.items.length === 1;
    for (const delta of [-1, 1]) {
      const qty = item.quantity + delta;
      const ask = 'set ' + item.id + ' to ' + qty;
      const button = action(delta < 0 ? '−' : '+', ask);
      button.setAttribute('aria-label', (delta < 0 ? 'Decrease ' : 'Increase ') +
        (single ? 'quantity' : item.name));
      button.dataset.qty = single ? qty : '';
      button.dataset.bound = String(qty < (single ? 1 : 0) || qty > 30);
      edit.append(button);
    }
    area.append(edit);
  }
  if (data.eta) area.append(element('p', 'Estimated delivery · ' + data.eta + ' min'));
  if (optimistic) $('#status').textContent = 'Checking the new quantity…';
}

function controls(active) {
  stopVoice();
  busy = active;
  for (const button of document.querySelectorAll('button')) {
    button.disabled = active || button.dataset.bound === 'true' ||
      (button.id === 'preview' && !cart.items.length);
  }
  message.readOnly = active;
  for (const field of profile.querySelectorAll('input, select')) field.disabled = active;
  $('#loading').hidden = !active || modal.open;
  $('#cart').setAttribute('aria-busy', String(active));
}

function line(text, kind = 'reply') {
  $('#log').append(element('p', text, kind));
  $('#thread').scrollTop = $('#thread').scrollHeight;
}

async function start(p) {
  const city = p.city || 'Bengaluru';
  const response = await fetch('/api/eval/token', {
    signal: AbortSignal.timeout(15000), method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({city, budget:+p.budget, diet:p.diet,
      allergens:p.allergens.split(',').map(x => x.trim()).filter(Boolean)})
  });
  if (!response.ok) throw Error();
  const prior = token, next = (await response.json()).token;
  if (!next) throw Error();
  token = next;
  if (prior) {
    // Retire only the previous demo credential, independent of any signed-in cookie.
    void fetch('/api/logout', {method:'POST', credentials:'omit',
      headers:{Authorization:'Bearer ' + prior}, signal:AbortSignal.timeout(5000)}).catch(() => {});
  }
  if (!modal.open) return;
  tracking?.abort();
  $('#delivery').hidden = true;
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
  stopVoice();
  for (const [key,value] of Object.entries(settings)) profile.elements[key].value = value;
  $('#point-label').textContent = (settings.city || 'Bengaluru') + ' delivery point';
  $('#issue').textContent = '';
  modal.showModal();
};
profile.elements.city.onchange = () => {
  const city = profile.elements.city.value;
  const point = CITIES[city];
  if (point) {
    profile.elements.lat.value = point.lat;
    profile.elements.lon.value = point.lon;
  }
  $('#point-label').textContent = city + ' delivery point';
};
$('#close').onclick = () => modal.close();
modal.oncancel = event => { if (busy) event.preventDefault(); };
profile.onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const draft = Object.fromEntries(new FormData(profile));
  controls(true);
  $('#issue').textContent = 'Starting demo…';
  try {
    await start(draft);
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
  let approval, alternatives, reply, received = false, changed = false;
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
      if (event === 'alternatives') alternatives = data;
      if (event === 'placed') {
        recent = true;
        watch(data);
      }
      if (event === 'reply') {
        reply = data;
        if (data.startsWith('Connection interrupted')) throw Error();
        if (previous && cart.total && cart.total !== previous && !changed) {
          line('Total changed from ' + money(previous) + ' to ' + money(cart.total) + '.');
          changed = true;
        }
        line(data);
        speak(data);
      }
    }
    if (!reply) throw Error();
    if (received) uncertain = false;
    if (approval) approve(approval);
    else if (alternatives === 0) $('#actions').append(action('Show alternatives', 'show alternatives'));
    else if (alternatives) {
      for (let i = 1; i <= alternatives; i++) $('#actions').append(action('Choose ' + i, 'choose ' + i));
    }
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
// Time changes only the proposed search. The user still chooses it.
const hour = Number(new Intl.DateTimeFormat('en-GB', {
  timeZone:'Asia/Kolkata', hour:'2-digit', hourCycle:'h23'
}).format(new Date()));
const meal = hour < 5 ? 'Late-night rice' : hour < 11 ? 'Breakfast dosa' :
  hour < 16 ? 'Lunch biryani' : hour < 19 ? 'Evening dosa' : 'Dinner paneer';
$('#season').textContent = meal;
$('#season').dataset.ask = 'Order ' + meal.split(' ').pop();

let tracking;
async function watch(id) {
  tracking?.abort();
  tracking = new AbortController();
  const {signal} = tracking;
  const panel = $('#delivery');
  panel.hidden = false;
  const label = element('span', 'Connecting to delivery updates…');
  panel.replaceChildren(label, action('My usual', 'my usual'));
  let failures = 0;
  while (!signal.aborted) {
    try {
      const response = await fetch('/api/genie/status?order_id=' + encodeURIComponent(id), {
        headers:{Authorization:'Bearer ' + token},
        signal:AbortSignal.any([signal, AbortSignal.timeout(70000)])
      });
      if (signal.aborted) return;
      if ([401,403,404,429].includes(response.status)) break;
      if (!response.ok) throw Error();
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      while (true) {
        const {done,value} = await reader.read();
        if (signal.aborted) return;
        if (done) break;
        const rows = (buffer + value).split('\n');
        buffer = rows.pop();
        for (const row of rows) {
          if (!row.startsWith('data:')) continue;
          const {status,minutes} = JSON.parse(row.slice(5));
          const terminal = ['CANCELLED','DELIVERED'].includes(status);
          label.textContent = 'Order · ' + status.toLowerCase().replaceAll('_',' ') +
            (terminal ? '' : ' · ' + minutes + ' min left');
          if (terminal) {
            if (status === 'CANCELLED') panel.querySelector('button')?.remove();
            return;
          }
          failures = 0;
        }
      }
    } catch {
      if (signal.aborted) return;
      label.textContent = 'Reconnecting to delivery updates…';
    }
    if (++failures > 4) break;
    await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** (failures - 1)));
  }
  if (!signal.aborted) label.textContent = 'Updates paused. Ask Genie to track your order.';
}

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognition;
const mic = $('#mic'), speaker = $('#speaker');
mic.hidden = !Recognition;
speaker.hidden = !window.speechSynthesis || !window.SpeechSynthesisUtterance;
function audioHint(text) {
  $('#audio').hidden = !text;
  $('#audio').textContent = text;
}
function stopVoice() {
  const previous = recognition;
  recognition = null;
  previous?.abort();
  mic.setAttribute('aria-pressed', 'false');
  audioHint('');
}
mic.onclick = () => {
  if (busy) return;
  if (recognition) return stopVoice();
  window.speechSynthesis?.cancel();
  try {
    const input = recognition = new Recognition();
    input.lang = 'en-IN';
    input.interimResults = false;
    input.maxAlternatives = 1;
    input.continuous = false;
    input.onresult = event => {
      if (recognition !== input) return;
      const transcript = (event?.results?.[0]?.[0]?.transcript || '').trim();
      if (!transcript) {
        audioHint('No speech captured. Type your request or try again.');
        message.focus();
        return;
      }
      // Never auto-submit voice input: user must review and edit before sending.
      message.value = (message.value + ' ' + transcript).trim().slice(0,600);
      audioHint('Review your words, then press Send.');
      message.focus();
    };
    input.onerror = event => {
      if (recognition !== input) return;
      const code = event?.error || '';
      if (code === 'no-speech') audioHint('No speech detected. Type your request or try again.');
      else if (code === 'not-allowed' || code === 'service-not-allowed') {
        audioHint('Microphone permission unavailable. Type your request instead.');
      } else audioHint('Microphone unavailable. Type your request instead.');
      message.focus();
    };
    input.onend = () => {
      if (recognition !== input) return;
      recognition = null;
      mic.setAttribute('aria-pressed','false');
      if ($('#audio').textContent === 'Listening…') audioHint('');
    };
    mic.setAttribute('aria-pressed','true');
    audioHint('Listening…');
    input.start();
  } catch {
    stopVoice();
    audioHint('Voice unavailable. Type your request instead.');
    message.focus();
  }
};
speaker.onclick = () => {
  const wasOn = speaker.getAttribute('aria-pressed') === 'true';
  speaker.setAttribute('aria-pressed', String(!wasOn));
  if (wasOn) window.speechSynthesis?.cancel();
};
function speak(text) {
  if (speaker.getAttribute('aria-pressed') !== 'true') return;
  if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) return;
  try {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'en-IN';
    window.speechSynthesis.speak(utterance);
  } catch {
    audioHint('Read-aloud unavailable. Replies are shown in chat.');
  }
}
showPrefs();
draw(cart);
