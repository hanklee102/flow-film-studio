/* Interface translations only. Never pass user documents, prompts or API data through a DOM translator. */
(function (root) {
  'use strict';
  const catalogue = Object.create(null);
  const plainCatalogue = Object.create(null);
  const page = root.document;
  const language = page?.documentElement?.dataset.uiLanguage === 'en' ? 'en' : 'vi';
  const slotPattern = /__ms_ui_slot_(\d+)__/g;
  const attributes = /(\s+)([^\s"'<>\/=]+)(\s*=\s*)("[^"]*"|'[^']*'|[^\s"'=<>`]+)/g;
  const displayAttributes = new Set(['title', 'placeholder', 'aria-label', 'alt']);
  const blocked = new Set(['script', 'style', 'textarea', 'code', 'pre']);

  function decodeEntities(value) {
    const named = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0' };
    return value.replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi, (entity, name) => {
      if (name[0] !== '#') return named[name.toLowerCase()] ?? entity;
      const number = /^#x/i.test(name) ? parseInt(name.slice(2), 16) : +name.slice(1);
      return number > 0 && number <= 0x10ffff ? String.fromCodePoint(number) : entity;
    });
  }

  function add(messages) {
    for (const [source, translated] of Object.entries(messages)) {
      if (typeof translated !== 'string' || !translated) throw new Error('Invalid interface translation');
      catalogue[source] = translated;
      plainCatalogue[decodeEntities(source).replace(/\s+/g, ' ')] = decodeEntities(translated);
    }
  }

  function unit(raw, html = false) {
    if (language !== 'en' || !raw.trim()) return raw;
    const leading = raw.match(/^\s*/)[0], trailing = raw.match(/\s*$/)[0];
    const slots = [];
    const key = raw.trim().replace(/\s+/g, ' ').replace(slotPattern, (_, index) => {
      slots.push(index);
      return `{${slots.length - 1}}`;
    });
    const translated = (html ? catalogue : plainCatalogue)[key];
    if (translated === undefined) return raw;
    return leading + translated.replace(/\{(\d+)\}/g, (token, index) =>
      slots[index] === undefined ? token : `__ms_ui_slot_${slots[index]}__`) + trailing;
  }

  // Work on CODE literals before any interpolation. Attribute IDs, values, URLs and event handlers are untouched.
  function markup(raw) {
    const skip = [];
    return (raw.match(/<!--[\s\S]*?-->|<(?:[^"'<>]|"[^"]*"|'[^']*')*>|[^<]+|</g) || []).map(token => {
      if (token.startsWith('<!--')) return token;
      if (!token.startsWith('<')) return skip.length ? token : unit(token, true);
      const tag = token.match(/^<\s*(\/?)\s*([a-z][\w-]*)/i);
      const insideBlocked = skip.length > 0;
      if (tag && blocked.has(tag[2].toLowerCase())) {
        const name = tag[2].toLowerCase();
        if (tag[1]) {
          const index = skip.lastIndexOf(name);
          if (index >= 0) skip.splice(index);
        } else if (!/\/\s*>$/.test(token)) skip.push(name);
      }
      if (insideBlocked) return token;
      return token.replace(attributes, (match, space, name, equals, value) => {
        // Consume every attribute as a unit, including data/href/event values that contain quote-like text.
        if (!displayAttributes.has(name.toLowerCase())) return match;
        const quoted = value[0] === '"' || value[0] === "'";
        const quote = quoted ? value[0] : '"';
        const text = quoted ? value.slice(1, -1) : value;
        const translated = unit(text, true);
        if (translated === text) return match;
        // Attribute translations are trusted catalogue text, but quotes must still be escaped for HTML.
        const safe = translated.replace(quote === '"' ? /"/g : /'/g, quote === '"' ? '&quot;' : '&#39;');
        return `${space}${name}${equals}${quote}${safe}${quote}`;
      });
    }).join('');
  }

  function text(value) {
    const raw = String(value ?? '');
    return /<\/?[a-z][\s\S]*>/i.test(raw) ? markup(raw) : unit(raw);
  }

  // Known server notices use an exact plain-text lookup; never parse provider/error text as HTML.
  function message(value) {
    const raw = String(value ?? '');
    if (language !== 'en' || !raw.trim()) return raw;
    const translated = plainCatalogue[raw.trim().replace(/\s+/g, ' ')];
    return translated === undefined ? raw : raw.match(/^\s*/)[0] + translated + raw.match(/\s*$/)[0];
  }

  function template(strings, ...values) {
    const raw = strings.map((part, index) => part + (index < values.length ? `__ms_ui_slot_${index}__` : '')).join('');
    // Values are inserted AFTER translation, once each; they never become catalogue lookup keys or HTML to scan.
    return text(raw).replace(slotPattern, (_, index) => String(values[+index]));
  }

  function applyStatic(document) {
    // Called exactly once before app.js renders any customer/project data into the static index shell.
    document.documentElement.lang = language;
    const skipElement = element => !!element.closest('script,style,textarea,code,pre,[data-ui-skip]');
    const walker = document.createTreeWalker(document.body, 4);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!skipElement(node.parentElement)) node.nodeValue = unit(node.nodeValue);
    }
    for (const element of document.body.querySelectorAll('[title],[placeholder],[aria-label],[alt]')) {
      if (element.closest('script,style,code,pre,[data-ui-skip]')) continue;
      for (const name of ['title', 'placeholder', 'aria-label', 'alt']) {
        if (element.hasAttribute(name)) element.setAttribute(name, unit(element.getAttribute(name)));
      }
    }
  }

  root.MuseI18n = Object.freeze({ add, text, message, template, applyStatic, language, locale: language === 'en' ? 'en-US' : 'vi-VN' });
  root.uiText = text;
  root.uiMessage = message;
  root.uiTemplate = template;
})(typeof window === 'undefined' ? globalThis : window);
