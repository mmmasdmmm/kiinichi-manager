// その日の予定の取得元（D-032）。生活の時刻は設定の「毎日の時刻」（routine.js）、予定はアプリの中の予定（calendar.js。D-164）。
// 予定画面の1日の一覧も月表示もホームも、ここ（eventsOn）を読む。名前の SampleData は仮の予定を出していたころのまま（仮の予定は D-164 でやめた）。
//   kind … 'routine'＝毎日の生活の時刻（起床・食事など。D-048）／'event'＝予定
//   allDay … 時刻のない終日の予定
const SampleData = (() => {
  // その日（暦日）の予定。終日が先、あとは時刻順。
  // 生活の時刻は設定の「毎日の時刻」（routine.js。D-048）から。深夜0〜4時の時刻は、前の日の分としてこの日に並ぶ
  function eventsOn(date) {
    const day = startOfDay(date);
    const list = [...Routine.eventsFor(addDays(day, -1)), ...Routine.eventsFor(day)].filter((e) => dateStr(e.at) === dateStr(day));
    list.push(...Calendar.eventsOn(date));
    return list.sort((a, b) => (a.allDay !== b.allDay ? (a.allDay ? -1 : 1) : a.at - b.at));
  }
  // 時刻のある予定だけ（ホームの「次の予定」用）
  function todayEvents(now = new Date()) {
    return eventsOn(now).filter((e) => !e.allDay);
  }
  return { eventsOn, todayEvents };
})();
