// Сквозной тест в настоящем браузере. Запускать на ЧИСТОЙ базе: первый зарегистрированный пользователь станет админом.
//   docker compose down -v && docker compose up -d      (в корне проекта)
//   cd e2e && npm install && npm test
import { launch, api, regApi, uploadApi, openAs, openTask, dragCard, clickText, shot, sleep } from "./lib.mjs";

const errors = [], results = [];
const step = async (name, fn) => {
  try { await fn(); results.push(`ok   ${name}`); }
  catch (e) { results.push(`FAIL ${name}: ${e.message.split("\n")[0]}`); }
};
const eq = (a, b, what) => { if (a !== b) throw new Error(`${what}: ожидали ${b}, получили ${a}`); };

// ---- подготовка через API ----
const admin = await regApi("Админ");
if (admin.role !== "admin") {
  console.log("База не пустая: первый пользователь должен стать админом.\nВыполните `docker compose down -v`, запустите стек заново и повторите.");
  process.exit(2);
}
const dir = await regApi("Дарья"), art = await regApi("Артём"), cli = await regApi("Клиент");
await api("PATCH", `/users/${dir.id}/role`, admin.token, { role: "art_director" });
const P = (await api("POST", "/projects", dir.token, { name: "Дракон", template: "character" })).id;
await api("POST", `/projects/${P}/members`, dir.token, { user_id: art.id, role: "artist" });
await api("POST", `/projects/${P}/members`, dir.token, { user_id: cli.id, role: "client" });
const board = (token) => api("GET", `/projects/${P}/board`, token);
const stages = (await board(dir.token)).stages;
const mk = (body) => api("POST", `/projects/${P}/tasks`, dir.token, body);
const T1 = await mk({ title: "Модель дракона", assignee_id: art.id, client_visible: true, description: "Хайполи модель" });
const T2 = await mk({ title: "Текстуры дракона", assignee_id: art.id });
const T3 = await mk({ title: "Риг дракона" });
await api("PATCH", `/tasks/${T1.id}`, dir.token, { story_points: 8, due_date: "2030-01-10" });
await api("PATCH", `/tasks/${T2.id}`, dir.token, { story_points: 5, due_date: "2020-01-01" });
await api("POST", `/tasks/${T2.id}/dependencies`, dir.token, { depends_on_id: T1.id, until_stage_id: stages[1].id });
const a = await uploadApi(dir.token, T1.id); await uploadApi(dir.token, T1.id, a.id);

const browser = await launch();

// ---- арт-директор ----
const page = await openAs(browser, dir, errors, "director");
await step("доска: чипы, просроченный срок, замок зависимости", async () => {
  await sleep(500);
  const txt = await page.$eval(".board", (e) => e.textContent);
  for (const s of ["8 SP", "Видна заказчику", "Ждёт: Модель дракона"]) if (!txt.includes(s)) throw new Error(`нет «${s}»`);
  eq(await page.$$eval(".chip.late", (e) => e.length), 1, "просроченных сроков");
  await shot(page, "10-board");
});
await step("боковая панель: поле нового проекта не вылезает", async () => {
  const r = await page.evaluate(() => {
    const aside = document.querySelector("aside").getBoundingClientRect();
    return [...document.querySelectorAll("aside form input, aside form select")].map((e) => e.getBoundingClientRect().right - aside.right);
  });
  if (r.length === 0 || r.some((x) => x > 0.5)) throw new Error("вылезает за панель на " + r.map((x) => x.toFixed(0)).join(", ") + " px");
});
await step("панель: метка на модели", async () => {
  await openTask(page, "Модель дракона");
  await page.waitForSelector(".viewer canvas"); await sleep(2500);
  await clickText(page, ".panel button", "Поставить метку");
  const box = await (await page.$(".viewer canvas")).boundingBox();
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.55);
  await page.waitForSelector(".pin-form textarea", { timeout: 4000 });
  await page.type(".pin-form textarea", "Здесь нужна фаска");
  await clickText(page, ".pin-form button", "Сохранить метку");
  await page.waitForSelector(".pin-marker", { timeout: 4000 }); await sleep(600);
  await shot(page, "11-pin");
});
await step("ответ на метку стоит под текстом метки", async () => {
  await clickText(page, ".pins li", "Здесь нужна фаска");
  await page.waitForSelector(".reply-form input");
  await page.type(".reply-form input", "Сделаю");
  await page.keyboard.press("Enter"); await sleep(600);
  eq(await page.$$eval(".reply", (e) => e.length), 1, "ответов");
  const under = await page.evaluate(() => {
    const li = document.querySelector(".pins li.sel");
    return li.querySelector(".replies").getBoundingClientRect().top >= li.querySelector("div").getBoundingClientRect().bottom - 1;
  });
  if (!under) throw new Error("блок ответов расположен рядом с текстом, а не под ним");
  await shot(page, "12-reply", ".panel");
});
for (const [m, f] of [["Сетка", "13-wire"], ["Глина", "14-clay"], ["Нормали", "15-normals"]]) {
  await step(`режим «${m}»`, async () => { await clickText(page, ".viewer-modes button", m); await sleep(700); await shot(page, f, ".viewer"); });
}
await step("инфо о модели: 12 треугольников, размер в КБ", async () => {
  await clickText(page, ".viewer-modes button", "Обычный");
  await clickText(page, ".viewer-tools button", "Инфо"); await sleep(500);
  const txt = await page.$eval(".viewer-info", (e) => e.textContent);
  if (!/12/.test(txt)) throw new Error("нет числа треугольников: " + txt);
  const opt = await page.$eval('.toolbar select:nth-of-type(2)', (e) => e.options[e.selectedIndex].textContent);
  if (!/КБ/.test(opt)) throw new Error("размер файла показан неверно: " + opt);
  await shot(page, "16-info", ".viewer");
});
await step("редактирование описания сохраняется", async () => {
  await page.$eval(".task-fields textarea", (e) => (e.value = ""));
  await page.type(".task-fields textarea", "Новое описание");
  await page.click(".title-input"); await sleep(700);
  eq((await board(dir.token)).tasks.find((x) => x.id === T1.id).description, "Новое описание", "описание");
});
await step("закрытие панели", async () => { await clickText(page, ".panel button", "Закрыть"); await sleep(300); if (await page.$(".panel")) throw new Error("панель осталась"); });
await step("перетаскивание карточки в «Моделинг»", async () => {
  await dragCard(page, "Риг дракона", "Моделинг");
  eq((await board(dir.token)).tasks.find((x) => x.id === T3.id).stage_id, stages[1].id, "этап");
  await shot(page, "17-after-drag");
});
await step("аналитика: карточки, этапы, загрузка, просрочка", async () => {
  await clickText(page, ".tabs button", "Аналитика");
  await page.waitForSelector(".stat");
  const stats = await page.$$eval(".stat", (els) => Object.fromEntries(els.map((e) => [e.querySelector("span").textContent, e.querySelector("b").textContent])));
  eq(stats["Всего задач"], "3", "всего задач");
  eq(stats["Просрочено"], "1", "просрочено");
  eq(stats["Без исполнителя"], "1", "без исполнителя");
  const txt = await page.$eval(".analytics", (e) => e.textContent);
  for (const w of ["Моделинг", "Артём", "Текстуры дракона"]) if (!txt.includes(w)) throw new Error(`нет «${w}»`);
  await shot(page, "24-analytics");
  await clickText(page, ".tabs button", "Доска");
  await page.waitForSelector(".board .column");
});
await step("редактор этапов: добавление", async () => {
  await clickText(page, ".board-head button", "Этапы"); await page.waitForSelector(".stage-list");
  await page.type(".panel form input", "Ревью"); await clickText(page, ".panel form button", "Добавить"); await sleep(700);
  eq(await page.$$eval(".stage-list li", (e) => e.length), 7, "этапов");
  await shot(page, "18-stages", ".panel");
  await clickText(page, ".panel button", "Закрыть");
});
await step("панель участников", async () => {
  await clickText(page, ".board-head button", "Участники"); await page.waitForSelector(".panel .pins");
  eq(await page.$$eval(".panel .pins > li", (e) => e.length), 3, "участников");
  await shot(page, "19-members", ".panel"); await clickText(page, ".panel button", "Закрыть");
});

await step("уведомления: счётчик, список и переход к задаче", async () => {
  const ap = await openAs(browser, art, errors, "artist-notes");
  await ap.waitForSelector(".bell .badge");
  const n = Number(await ap.$eval(".bell .badge", (e) => e.textContent));
  if (!(n >= 3)) throw new Error("счётчик " + n);
  await clickText(ap, ".bell", "Уведомления");
  await ap.waitForSelector(".note.unread");
  await shot(ap, "23-notifications", ".panel");
  await clickText(ap, ".note", "Вам назначена задача");
  await ap.waitForSelector(".panel .title-input", { timeout: 5000 });
  const title = await ap.$eval(".panel .title-input", (e) => e.value);
  if (!/Модель|Текстуры/.test(title)) throw new Error("открылась не та задача: " + title);
  await sleep(300);
  const left = Number((await ap.$eval(".bell .badge", (e) => e.textContent)));
  if (left !== n - 1) throw new Error(`после чтения счётчик ${left}, ожидали ${n - 1}`);
});

// ---- исполнитель ----
await step("исполнитель: не видит чужую задачу в движении и не меняет назначения", async () => {
  const ap = await openAs(browser, art, errors, "artist");
  eq(await ap.$$eval(".card", (e) => e.length), 3, "карточек");
  await openTask(ap, "Модель дракона");
  eq(await ap.$$eval(".client-opts", (e) => e.length), 0, "блок видимости для заказчика у исполнителя");
  eq(await ap.$$eval(".btn-danger", (e) => e.length), 0, "кнопка удаления у исполнителя");
});

// ---- заказчик ----
await api("POST", `/tasks/${T1.id}/move`, dir.token, { stage_id: stages[5].id, index: 0 });
const cp = await openAs(browser, cli, errors, "client");
await step("заказчик: видит все этапы и только свою задачу", async () => {
  const cards = await cp.$$eval(".card .title", (e) => e.map((x) => x.textContent));
  if (cards.length !== 1 || !cards[0].includes("Модель")) throw new Error("видит: " + cards.join(", "));
  if ((await cp.$$(".column")).length < 7) throw new Error("колонок меньше 7");
  await shot(cp, "20-client-board");
});
await step("заказчик: версии, скачивание, нет загрузки и скриншота", async () => {
  await openTask(cp, "Модель дракона"); await cp.waitForSelector(".viewer canvas"); await sleep(2500);
  const btns = await cp.$$eval(".panel .btn, .viewer-tools button", (e) => e.map((x) => x.textContent));
  if (!btns.some((t) => t.includes("Скачать"))) throw new Error("нет кнопки скачивания");
  if (btns.some((t) => t.includes("Новая"))) throw new Error("есть загрузка");
  if (btns.some((t) => t.includes("Скриншот"))) throw new Error("есть скриншот");
  await shot(cp, "21-client-panel");
});
await step("заказчик: метка и принятие", async () => {
  await clickText(cp, ".panel button", "Поставить метку");
  const box = await (await cp.$(".viewer canvas")).boundingBox();
  await cp.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.5);
  await cp.waitForSelector(".pin-form textarea"); await cp.type(".pin-form textarea", "Цвет темнее");
  await clickText(cp, ".pin-form button", "Сохранить метку"); await sleep(600);
  await clickText(cp, ".approval button", "Принять"); await sleep(900);
  eq((await board(cli.token)).tasks.find((x) => x.id === T1.id).approval_status, "approved", "статус");
  await shot(cp, "22-client-approved", ".panel");
});
await step("заказчик: запрос к студии", async () => {
  await clickText(cp, ".panel button", "Закрыть");
  await cp.type(".add-task input", "Нужна версия с крыльями"); await clickText(cp, ".add-task button", "Отправить запрос"); await sleep(800);
  eq(await cp.$$eval(".card .title", (e) => e.length), 2, "карточек");
});

console.log(results.join("\n"));
console.log("ошибки браузера:", errors.length ? "\n" + [...new Set(errors)].join("\n") : "нет");
await browser.close();
process.exitCode = results.some((r) => r.startsWith("FAIL")) || errors.length ? 1 : 0;
