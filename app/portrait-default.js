// 最初から入っている立ち絵と表情（D-222）。画像は app/img/portrait/ に置き、ここに書く。null の間は紋章を出す。
// 画面（portrait.js・face.js）と Service Worker（sw.js。端末に取っておき、オフラインでも出す）の両方が読む。
// base・faces の中身は { src: 'img/portrait/…', w, h, alpha }（alpha は背景が透明なら true）。faces はある分だけ（鍵は morning 朝・work 仕事中・worried 心配・soft 柔らかい・late 深夜・trouble 困り・shy 照れ）。
// scale・x・y・ui・spots は最初の置き方（db.portrait と同じ形）。
// 絵を差し替えるときはファイル名も変える（前の絵に合わせた置き方と、端末に取ってある前の絵を使わないように）。
// 例：{ base: { src: 'img/portrait/base-1.webp', w: 900, h: 1200, alpha: false }, faces: { morning: { … } }, scale: 1, x: 0, y: 0, ui: 0, spots: { head: [{ x: 0.5, y: 0.1, r: 0.08 }] } }
const PORTRAIT_DEFAULT = null;
