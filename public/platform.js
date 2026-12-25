/* Одна обёртка над Telegram WebApp и MAX Bridge. В браузере SDK не грузятся вовсе. */
const TG = /tgWebApp/.test(location.hash + location.search);
const MAX = /WebAppData|WebAppPlatform/.test(location.hash);
const KEY = 'mesto:platform';
let saved = '';
try { saved = sessionStorage.getItem(KEY) || ''; } catch { /* хранилище закрыто */ }

const script = (src) => new Promise((ok) => {
  const s = document.createElement('script');
  s.src = src; s.onload = () => ok(true); s.onerror = () => ok(false);
  document.head.append(s); setTimeout(() => ok(false), 5000);
});
const quiet = (fn) => { try { return fn(); } catch { return undefined; } };

function back(btn) {
  let cb = null;
  return (fn) => quiet(() => {
    if (cb) btn.offClick(cb);
    cb = fn;
    if (fn) { btn.onClick(fn); btn.show(); } else btn.hide();
  });
}

async function init() {
  if (TG || (!MAX && saved === 'telegram')) {
    await script('vendor/telegram-web-app.js');
    const w = window.Telegram?.WebApp;
    if (w?.initData) {
      quiet(() => sessionStorage.setItem(KEY, 'telegram'));
      w.ready(); w.expand();
      quiet(() => { w.setHeaderColor('#0e3b40'); w.setBackgroundColor('#ffffff'); });
      return {
        name: 'telegram', initData: w.initData, startParam: w.initDataUnsafe?.start_param || '',
        haptic: () => quiet(() => w.HapticFeedback.notificationOccurred('success')),
        setBack: back(w.BackButton),
        share: (url, text) => w.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`),
        askPhone: w.isVersionAtLeast?.('6.9') ? () => new Promise((ok) => w.requestContact((sent, r) => ok(sent && r?.response ? { contact: r.response } : null))) : null,
      };
    }
  }
  if (MAX || saved === 'max') {
    await script('vendor/max-web-app.js');
    const w = window.WebApp;
    if (w?.initData) {
      quiet(() => sessionStorage.setItem(KEY, 'max'));
      quiet(() => w.ready());
      return {
        name: 'max', initData: w.initData, startParam: w.initDataUnsafe?.start_param || '',
        haptic: () => quiet(() => w.HapticFeedback.notificationOccurred('success')),
        setBack: w.BackButton ? back(w.BackButton) : () => {},
        share: w.shareMaxContent ? (url, text) => quiet(() => w.shareMaxContent({ text, link: url })) : null,
        // Подпись контакта в MAX описана неоднозначно, поэтому номер только подставляем, а код всё равно спрашиваем
        askPhone: typeof w.requestContact === 'function' ? async () => { try { const r = await w.requestContact(); return r?.phone ? { phone: r.phone } : null; } catch { return null; } } : null,
      };
    }
  }
  return { name: 'web', initData: '', startParam: '', haptic() {}, setBack() {}, share: null, askPhone: null };
}
export const platform = await init();
