// 今週の話題（D-244）。欄は D-259 でなくした（書く所はもうない）。前に書いた分は消さず、その週の週報までは、
// 今までどおり「この週のこと」の1つ目で触れる（weekly.js・送信サーバー）。ここは読むだけ。
// 保存してある所は localStorage の db.topic（週の初めの日付ごと）。
const Topic = (() => {
  const load = () => { const t = Store.read(DB.topic, {}); return t && typeof t === 'object' && !Array.isArray(t) ? t : {}; };
  const text = (week) => String((load()[week] || {}).text || '').trim();
  // これから週報に渡すかもしれない話題が残っているか（from の週から後）。送るものの説明に「今週の話題」を残すかを決める
  const left = (from) => Object.keys(load()).some((w) => w >= from && text(w));
  return { text, left };
})();
