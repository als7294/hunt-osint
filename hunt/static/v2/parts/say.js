// What she typed about someone, in her own words → the facts in it, as she types. No model: plain patterns, so the
// chips under the box keep up with the keys (the server's reader, POST /api/intake, fills in what these miss).
// Each thing found is cut out of the text and a comma left in its place, so the next rule doesn't read it again;
// whatever is left over is kept, as typed, in `extra`.
//   read('dana mercer 6/14/87 brandon fl @danamercer cant lift 10 lb')
//   → { name: ['Dana Mercer'], dob: '6/14/87', address: ['Brandon, FL'], handle: ['danamercer'], limits: 'Can’t lift 10 lb', … }
const MONTH = '(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\\.?';
const DATE = `\\d{1,2}[/.-]\\d{1,2}[/.-]\\d{2,4}|\\d{4}-\\d\\d-\\d\\d|${MONTH} \\d{1,2}(?:st|nd|rd|th)?,? \\d{4}|\\d{1,2}(?:st|nd|rd|th)? ${MONTH},? \\d{4}`;
const STATES = Object.fromEntries(('Alabama AL|Alaska AK|Arizona AZ|Arkansas AR|California CA|Colorado CO|Connecticut CT|Delaware DE|Florida FL|Georgia GA|Hawaii HI|Idaho ID|Illinois IL|Indiana IN|Iowa IA|Kansas KS|Kentucky KY|' +
  'Louisiana LA|Maine ME|Maryland MD|Massachusetts MA|Michigan MI|Minnesota MN|Mississippi MS|Missouri MO|Montana MT|Nebraska NE|Nevada NV|New Hampshire NH|New Jersey NJ|New Mexico NM|New York NY|North Carolina NC|North Dakota ND|' +
  'Ohio OH|Oklahoma OK|Oregon OR|Pennsylvania PA|Rhode Island RI|South Carolina SC|South Dakota SD|Tennessee TN|Texas TX|Utah UT|Vermont VT|Virginia VA|Washington WA|West Virginia WV|Wisconsin WI|Wyoming WY|District of Columbia DC')
  .split('|').map(s => [s.slice(0, -3).toLowerCase(), s.slice(-2)]));
const ABBR = Object.values(STATES), FULL = Object.keys(STATES).join('|');
const WORDY = new Set('IN OR ME HI OK OH LA PA MA DE CO ID AL MO MT NE MS'.split(' ')); // also everyday words: only a state after a comma, a city word like "in", or in capitals
const STATE = `${FULL}|${ABBR.join('|')}`, abbr = s => STATES[s.toLowerCase()] || s.toUpperCase();
const CITY_LEAD = 'st|st\\.|saint|fort|ft|ft\\.|new|san|los|las|el|port|west|east|north|south|lake|palm|cape|mount|santa|winter|coral|boca|key|del|la|des|grand|little|big|royal|green';
const STREET = 'st|street|ave|avenue|dr|drive|rd|road|blvd|boulevard|ln|lane|ct|court|way|pl|place|cir|circle|hwy|highway|ter|terrace|trl|trail|pkwy|parkway|loop|run|pass|row';
const KIN = 'wife|husband|spouse|partner|girlfriend|boyfriend|fianc[eé]e?|mother|mom|father|dad|brother|sister|son|daughter|roommate|friend|boss|ex-?wife|ex-?husband|cousin|uncle|aunt';
const NAME = "[A-Za-z][A-Za-z'’-]*\\.?";
const STOP = new Set(('born dob age aged lives living live from in at who is was has had with and the his her their he she they works worked work hurt injured claims claim says said cant cannot drives drive male female man woman ' +
  'year years old on of a an to for about not no it this that owns has have got does did posts posted uses used goes aka').split(' '));
const LEAD = /^(?:(?:please|pls|can you|could you|i need(?: you)? to|we need to|need to|i want to|lets|let's)\s+)?(?:find|hunt(?: for| down)?|look(?:ing)? (?:for|up|into)|search(?:ing)? for|locate|track down|check(?: out| on)?|who is|investigate|run|tell me about|pull)\s+(?:me\s+)?(?:(?:a|an|the|this)\s+)?(?:(?:guy|man|woman|person|claimant|subject|someone)\s+(?:named|called)\s+)?/i;
const title = s => /[A-Z]/.test(s) ? s : s.replace(/(^|[\s-])([a-z])/g, (m, a, b) => a + b.toUpperCase());

export function read(text) {
  let t = ` ${String(text || '').replace(/\s*\n+\s*/g, ' , ').replace(/\s+/g, ' ')} `;
  const out = { name: [], dob: '', handle: [], email: [], phone: [], address: [], injury_date: '', age: '', limits: '', people: [], link: [], extra: '' };
  const add = (k, v) => { v = String(v).trim().replace(/\s+/g, ' '); if (v && !out[k].some(x => x.toLowerCase() === v.toLowerCase())) out[k].push(v); };
  const take = (re, fn) => { t = t.replace(re, (...m) => { const keep = fn(...m); return keep === false ? m[0] : ` , ${keep || ''} `; }); }; // fn returns false to leave it, or text to put back

  take(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, m => add('email', m.toLowerCase()));
  take(/(?:https?:\/\/|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|co|me|tv|app|us|gov)(?:\/[^\s,;]*)?/gi, m => add('link', m.replace(/[.,;)]+$/, '')));
  take(/(^|[\s(,])@([A-Za-z0-9_.]{2,30})(?![\w@])/g, (m, pre, h) => add('handle', h.replace(/\.+$/, '')));
  take(/\b(?:(?:username|handle|screen ?name|ig|insta|instagram|tiktok|snap|snapchat|twitter)\s*(?:[:=]|\bis\b)|(?:username|handle|screen ?name))\s*@?([A-Za-z0-9_.]{3,30})(?![\w@])/gi, (m, h) => add('handle', h.replace(/\.+$/, '')));
  // a date after "born" (or the first bare one) is the birthday; one after "hurt", "injured", "accident"… is the injury
  take(new RegExp(`(?:\\b(born|dob|d\\.o\\.b\\.?|birth ?day|birth ?date|date of birth|bday)\\b[^0-9a-z]{0,4}(?:(?:on|is|was)\\s+)?|(\\b(?:injur\\w*|hurt|accident|incident|doi|d\\.o\\.i\\.?|date of (?:loss|injury)|dol|fell|crash\\w*|wreck\\w*)\\b[^,;.]{0,28}?))?(?<![\\w/.-])(${DATE})(?![\\w/-])`, 'gi'),
    (m, born, hurt, d) => { d = d.replace(/(\d)(?:st|nd|rd|th)\b/gi, '$1');
      if (hurt) { if (out.injury_date) return false; out.injury_date = d; return hurt.replace(/\b(?:on|was|is|of)\s*$/i, ''); }
      if (!born && out.dob) return false; out.dob = d; });
  take(/(?<![\w/-])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?![\w/-])/g, m => add('phone', m.trim()));
  take(new RegExp(`(?<![\\w/-])\\d{1,6}[A-Za-z]?\\s+(?:[NSEW]\\.?\\s+)?(?:[A-Za-z0-9.'-]+\\s+){0,4}?(?:${STREET})\\b\\.?(?:,?\\s*(?:apt|unit|ste|suite|lot|#)\\.?\\s*[\\w-]+)?(?:,?\\s+[A-Za-z .'-]{2,28}?,?\\s+(?:${STATE})\\b(?:\\s+\\d{5}(?:-\\d{4})?)?)?`, 'gi'), m => add('address', m.replace(/^[\s,]+|[\s,]+$/g, '')));
  // "lives in Brandon, FL" · "Tampa, Florida" · "brandon fl" (a bare lowercase state takes one city word, plus "st", "fort", "new"… before it)
  take(new RegExp(`\\b(?:lives?|living|resides?|residing|located|based|moved to|from|near|out of|in)\\s+(?:in\\s+)?([A-Za-z][A-Za-z .'-]{1,27}?),?\\s+(${STATE})\\b(?:\\s+\\d{5})?`, 'gi'), (m, city, st) => add('address', `${title(city)}, ${abbr(st)}`));
  take(new RegExp(`\\b((?:(?:${CITY_LEAD})\\s+)?[A-Za-z][A-Za-z.'-]+)(,?)\\s+(${STATE})\\b(?:\\s+\\d{5})?`, 'gi'), (m, city, comma, st) => {
    if (STOP.has(city.toLowerCase()) || (st.length === 2 && !comma && st !== st.toUpperCase() && WORDY.has(st.toUpperCase()))) return false;
    if (st.length === 2 && st === st.toUpperCase() && WORDY.has(st) && !comma && city === city.toLowerCase()) return false; // "tell ME", "this OR that"
    add('address', `${title(city)}, ${abbr(st)}`); });
  take(new RegExp(`\\b(${KIN})\\b(?:\\s+(?:is|named|name is|called))?\\s*:?\\s+([A-Z][a-z'’-]+(?: [A-Z][a-z'’.-]+){0,2})`, 'g'), (m, rel, who) => add('people', `${who}, ${rel.toLowerCase()}`));
  take(/\b(?:works?|working|worked|employed) (?:at|for|by)\s+([A-Z][\w&'’.-]*(?: [A-Z&][\w&'’.-]*){0,4})/g, (m, who) => add('people', `${who}, employer`));
  take(/\b(?:(?:says?|claims?|states?|reports?|said)\s+(?:that\s+)?)?(?:(?:s?he|they)\s+)?(?:can'?t|can’t|can ?not|is unable to|unable to|not able to|isn'?t able to|no longer able to)\s+([^,.;]{3,90})/i, (m, what) => { out.limits = `Can’t ${what.trim()}`; });
  // an age: "age 34", "34 years old", "34yo", or a number standing alone between commas ("Kayla Ortiz, 34, Phoenix")
  const age = n => +n >= 13 && +n <= 110;
  take(/\b(?:age[ds]?\s*:?\s*(\d{2,3})|(\d{2,3})\s*(?:y\/?o\b|yrs?\.?(?: old)?\b|years?(?: old)?\b))/gi, (m, a, b) => { const n = a || b; if (!age(n) || out.age) return false; out.age = n; });
  take(/(^|,)\s*(\d{2,3})\s*(?=,|$)/g, (m, pre, n) => { if (!age(n) || out.age) return false; out.age = n; });
  take(new RegExp(`\\b(?:aka|a\\.k\\.a\\.?|also known as|goes by|nickname|maiden name)\\s*[:=]?\\s+(${NAME}(?: ${NAME}){0,2})`, 'gi'), (m, n) => add('name', title(n)));

  // the name: after "name is", or the words the text opens with (two to four of them, none an everyday word)
  const named = t.match(new RegExp(`\\b(?:name(?: is)?|named|claimant|subject|insured)\\s*[:=]?\\s+(${NAME}(?: ${NAME}){1,3})`, 'i'));
  const words = s => { const w = []; for (const x of s.trim().split(/\s+/)) { if (!new RegExp(`^${NAME}$`).test(x) || STOP.has(x.toLowerCase().replace(/\W/g, '')) || w.length === 4) break; w.push(x); } return w; };
  const lead = t.trimStart().match(LEAD)?.[0] || '', head = named ? named[1] : t.trimStart().slice(lead.length).replace(/^[\s,;]+/, '').split(/[,;:!?]| - | – /)[0], got = words(head);
  if (got.length >= 2) { out.name.unshift(title(got.join(' '))); t = t.replace(named ? named[0] : got.join(' '), ' , '); if (lead) t = t.replace(lead, ' '); }
  else {
    if (lead) t = t.replace(lead, ' ');
    // no name up front ("04/23/2002, Dorian Vell"): the first piece between commas that is a name and nothing else
    const piece = t.split(/[,;]/).map(x => x.trim()).find(x => { const w = words(x); return w.length >= 2 && w.join(' ') === x; });
    if (piece) { out.name.unshift(title(piece)); t = t.replace(piece, ' , '); }
  }

  const rest = t.replace(/(\s*,)+\s*/g, ', ').replace(/\s+/g, ' ').replace(/^[\s,.;]+|[\s,.;]+$/g, '');
  if (/[A-Za-z0-9]{3}/.test(rest)) out.extra = rest;
  return out;
}
