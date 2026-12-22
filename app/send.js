// フェーズ0 検証用：ブラウザからntfyへ通知を送る（scripts/ntfy_send.py のブラウザ版）。
// トピック名はユーザーが入力し、この端末の localStorage にのみ保存する。コードには埋め込まない。
const NTFY_SERVER = 'https://ntfy.sh';
const KEY = 'phase0.ntfyTopic';

const $ = (id) => document.getElementById(id);
const appUrl = new URL('index.html', location.href).href; // 同じ場所にある index.html
$('click').value = appUrl + '?source=ntfy';

try { $('topic').value = localStorage.getItem(KEY) || ''; } catch (_) { /* 保存できない環境でも動かす */ }
$('topic').addEventListener('change', () => {
  try { localStorage.setItem(KEY, $('topic').value.trim()); } catch (_) {}
});

$('gen-topic').addEventListener('click', () => {
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  const rand = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  $('topic').value = 'kiinichi-' + rand;
  $('topic').dispatchEvent(new Event('change'));
  setStatus('新しいトピック名を作りました。ntfyアプリでこの名前を購読し直してください。', '');
});

function setStatus(text, cls) {
  $('send-status').textContent = text;
  $('send-status').className = cls || '';
}

function hhmmss(d) {
  return d.toLocaleTimeString('ja-JP', { hour12: false });
}

// 送信内容を組み立てる（テストしやすいよう分けておく）
function buildPayload(topic, minutes, click, now = new Date()) {
  const payload = {
    topic,
    title: 'キィニチくん（検証）',
    // 検証用の1文。版ごとの文はセリフ集の notify_test に残してある（おためし版で使う予定。D-199）
    message: '通知テストだ。タップして開いてみろ。',
  };
  if (click) payload.click = click;
  if (minutes > 0) {
    const at = new Date(now.getTime() + minutes * 60_000);
    at.setMilliseconds(0);
    payload.delay = String(Math.floor(at.getTime() / 1000)); // ntfyのサーバー側予約
    payload.message += `（予定 ${hhmmss(at)}）`;
  }
  return payload;
}

$('send').addEventListener('click', async () => {
  const topic = $('topic').value.trim();
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(topic)) {
    setStatus('トピック名を入力してください（英数字・-・_ のみ）', 'ng');
    return;
  }
  const payload = buildPayload(topic, Number($('delay').value), $('click').value.trim());
  setStatus('送信中…', '');
  try {
    // Content-Type を付けない（text/plain 扱いの単純リクエスト）ことで、CORSの事前確認を避ける
    const res = await fetch(NTFY_SERVER + '/', { method: 'POST', body: JSON.stringify(payload) });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const when = data.time ? hhmmss(new Date(data.time * 1000)) : '?';
    setStatus(`送信しました（配信予定 ${when}）`, 'ok');
  } catch (e) {
    setStatus('送信失敗: ' + e.message, 'ng');
  }
});
