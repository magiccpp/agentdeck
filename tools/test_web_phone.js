#!/usr/bin/env node
// The web page on emulated phones and in a desktop browser, against a real deck that has a terminal
// attached. Needs Playwright with Chromium.   node tools/test_web_phone.js [folder for screenshots]
const {chromium, devices} = require("playwright");
const {spawn, execFileSync} = require("child_process");
const path = require("path");
const shots = process.argv[2];
let failed = 0;
const check = (who, what, ok, more = "") => { failed += !ok; console.log(`${ok ? "ok  " : "FAIL"} [${who}] ${what}${ok ? "" : "   " + String(more).replace(/\n\s*(?=\n)/g, "").slice(0, 1500)}`); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, ms = 8000) { const end = Date.now() + ms; let v; while (!(v = await fn()) && Date.now() < end) await sleep(100); return v; }

async function run(who, options, browser) {
  const srv = spawn("python3", [path.join(__dirname, "test_web.py"), "--serve"], {stdio: ["pipe", "pipe", "inherit"]});
  const info = JSON.parse(await new Promise(r => srv.stdout.once("data", d => r(String(d)))));
  const tm = (...a) => execFileSync("tmux", ["-L", info.socket, ...a]).toString();
  const outer = "o" + info.socket, ot = (...a) => execFileSync("tmux", ["-u", "-L", outer, ...a]).toString();
  const deskScreen = () => ot("capture-pane", "-p", "-t", "o");
  const sizes = () => tm("list-panes", "-s", "-t", "deck", "-F", "#{pane_id} #{pane_width}x#{pane_height} #{@adeck_key}");
  try {
    // somebody sits at the deck
    ot("-f", "/dev/null", "new-session", "-d", "-s", "o", "-x", "160", "-y", "45", `env -u TMUX tmux -u -L ${info.socket} attach -t deck`);
    ot("set", "-g", "status", "off");
    const ctx = await browser.newContext({...options, ignoreHTTPSErrors: true});       // a phone that opened the page past the warning
    await ctx.addInitScript(() => {                             // a speaker for the page's speech recognition
      window.SpeechRecognition = window.webkitSpeechRecognition = class {
        start() { window.ear = this; }
        stop() { setTimeout(() => this.onend && this.onend()); }
        abort() { this.stop(); }
      };
      window.hear = (...parts) => ear.onresult({results: parts.map(p => Object.assign([{transcript: p}], {isFinal: true}))});
      window.pause = () => { const was = ear; was.onend(); return ear !== was; };
    });
    const page = await ctx.newPage(), touch = !!options.hasTouch;
    const errors = [];
    page.on("pageerror", e => errors.push(String(e)));
    page.on("console", m => { if (m.type() === "error" && !/401|DISCONNECTED/.test(m.text())) errors.push(m.text()); });
    const tap = s => touch ? page.locator(s).first().tap() : page.locator(s).first().click();
    const shot = n => shots && page.screenshot({path: path.join(shots, `${who}-${n}.png`)});
    const rows = () => page.locator("#rows").innerText();

    await page.goto(info.url.split("#")[0]);
    check(who, "without the key there is only the sign-in page", await until(() => page.locator("#login").isVisible()) && !await page.locator("#app").isVisible());
    await page.goto("about:blank");
    await page.goto(info.url);
    await page.waitForSelector("#sessions .item");
    check(who, "the link signs in and leaves no token in the address bar", !page.url().includes("t="), page.url());
    check(who, "it is https, and the browser takes it for safe enough for the microphone",
      page.url().startsWith("https:") && await page.evaluate(() => isSecureContext), page.url());
    check(who, "no session looks active yet", await page.locator("#sessions .active").count() === 0);
    await shot("list");
    await page.fill("#search", "login");
    check(who, "search", await until(async () => await page.locator("#sessions .item").count() === 1));

    const desk = sizes();
    await tap("#sessions .item");
    check(who, "a tap resumes the session", await until(async () => (await rows()).includes("fake claude --resume")), await rows());
    check(who, "and it is on the desk", await until(() => deskScreen().includes("1 claude: Fix the login bug")), deskScreen());
    check(who, "the desk kept its size", sizes().split("\n")[0] === desk.split("\n")[0], sizes());
    if (touch) {
      await page.fill("#text", "hello from the phone");
      await tap("#send");
    } else {
      await page.locator("#text").focus();
      await page.keyboard.type("hello from the phone", {delay: 5});
      await page.keyboard.press("Enter");
    }
    check(who, "a message arrives once, and on the desk", await until(async () => (await rows()).split("hello from the phone").length === 3)
      && await until(() => deskScreen().includes("hello from the phone")), await rows());
    check(who, "nothing is wider than the page", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    // voice
    if (await page.getAttribute("#live", "aria-pressed") === "true") await tap("#live");
    const field = () => page.inputValue("#text"), codes = {};
    const lang = async want => { for (let i = 0; i < 3 && await page.innerText("#lang") !== want; i++) await tap("#lang"); };
    await lang("EN"); await tap("#mic");
    await page.evaluate(() => hear("please fix"));
    await page.evaluate(() => hear("please fix the", "tests"));
    codes.en = await page.evaluate(() => ear.lang);
    check(who, "voice: words show while they are spoken", await field() === "please fix the tests", await field());
    check(who, "voice: it goes on after a pause", await page.evaluate(() => pause()));
    await page.evaluate(() => hear("and commit"));
    check(who, "voice: the next phrase is added", await field() === "please fix the tests and commit", await field());
    await shot("voice");
    await lang("SV"); await sleep(50);
    await page.evaluate(() => hear("kör testerna på åäö")); codes.sv = await page.evaluate(() => ear.lang);
    check(who, "voice: Swedish, switched while listening", await field() === "please fix the tests and commit kör testerna på åäö", await field());
    check(who, "voice: silence ends it", !await page.evaluate(() => { pause(); return pause(); }) && await page.getAttribute("#mic", "aria-pressed") === "false");
    check(who, "voice: nothing was sent by itself", !(await rows()).includes("please fix"));
    await page.fill("#text", ""); await lang("中"); await tap("#mic");
    await page.evaluate(() => { hear("你好"); pause(); hear("请运行测试"); }); codes.zh = await page.evaluate(() => ear.lang);
    check(who, "voice: Chinese, without spaces", await field() === "你好请运行测试", await field());
    check(who, "voice: the three languages", JSON.stringify([codes.en, codes.sv, codes.zh]) === '["en-US","sv-SE","zh-CN"]', JSON.stringify(codes));
    await tap("#send"); await sleep(50);
    check(who, "voice: Send sends it and empties the field", await field() === "" && await until(async () => (await rows()).includes("你好请运行测试")), await rows());
    await page.evaluate(() => { ear.onerror({error: "service-not-allowed"}); ear.onend(); });
    check(who, "voice: when it is not allowed, it says what works", await page.locator("#voicebox").isVisible()
      && (await page.innerText("#voicebox")).includes("keyboard") && await page.getAttribute("#mic", "aria-pressed") === "false");
    await shot("novoice");
    await tap("#voicebox .main");
    if (!touch) await tap("#live");

    await tap("#fit");
    check(who, "Fit: as wide as the screen", await until(async () => await page.getAttribute("#fit", "aria-pressed") === "true"
      && await page.evaluate(() => meta.fit && term.scrollWidth <= term.clientWidth + 1)), sizes());
    check(who, "the desk says where it went", await until(() => deskScreen().includes("(remote)")), deskScreen());
    await shot("fit");
    await tap("#fit");
    check(who, "and it is back on the desk", await until(() => deskScreen().includes("1 claude: Fix the login bug") && !deskScreen().includes("(remote)")), deskScreen());

    if (touch) await tap("#back");
    await page.fill("#search", "");
    check(who, "the session with a window stands out, on top", await until(async () => await page.locator("#sessions .item").count() === 2
      && await page.locator("#sessions .active").count() === 1 && /Fix the login bug[^]*(open|working)[^]*window 1/.test(await page.locator("#sessions .item").first().innerText())),
      await page.innerText("#sessions"));
    await shot("active");
    await tap("#filter .open");
    check(who, "Active shows only those", await until(async () => await page.locator("#sessions .item").count() === 1));
    await tap("#filter button");
    await until(async () => await page.locator("#sessions .item").count() === 2);
    const kept = await page.evaluate(async () => { const r = document.querySelector("#sessions .item:last-child"); await loadState(); await loadState(); return r.isConnected; });
    check(who, "rows stay in place under the finger", kept);

    // a program that fills the screen and takes the mouse: the deck's own panel
    await page.locator(".item", {hasText: "Left panel"}).first()[touch ? "tap" : "click"]();
    check(who, "the left panel", await until(async () => (await rows()).includes("Database migration")), await rows());
    await tap("#live"); await tap("#live");
    await page.locator("#text").pressSequentially(":mkdir Web", {delay: 30});
    check(who, "live typing", await until(async () => (await rows()).includes(":mkdir Web_")), await rows());
    await page.keyboard.press("Backspace");
    check(who, "live backspace", await until(async () => (await rows()).includes(":mkdir We_")), await rows());
    await tap("[data-key=Enter]");
    check(who, "a folder was made, seen at the desk", await until(() => deskScreen().includes("We/")), deskScreen());
    await sleep(600);
    const box = await page.locator("#rows div", {hasText: "Database migration"}).first().boundingBox();
    touch ? await page.touchscreen.tap(box.x + 60, box.y + box.height / 2) : await page.mouse.click(box.x + 60, box.y + box.height / 2);
    check(who, "a tap selects the row under it", await until(async () => page.evaluate(() =>
      [...document.querySelectorAll("#rows div")].some(d => d.textContent.includes("Database migration") && [...d.children].some(s => s.style.backgroundColor === "rgb(228, 229, 232)")))));
    await shot("panel");
    if (touch) {
      const swipe = await page.evaluate(async ([x, y]) => {       // finger up over the list: the wheel,
        const t = $("term"), at = (type, yy) => t.dispatchEvent(new TouchEvent(type, {bubbles: true, cancelable: true,
          touches: type === "touchend" ? [] : [new Touch({identifier: 1, target: t, clientX: x, clientY: yy})]}));
        at("touchstart", y); at("touchmove", y + 30); at("touchmove", y + 90); at("touchend", y + 90);
        return queue.concat(sending ? [{mouse: 64}] : []).some(i => i.mouse === 64);
      }, [box.x + 60, box.y]);
      check(who, "a swipe turns the wheel", swipe);
    }

    if (touch) await tap("#back");
    await tap("#new");
    await page.locator("#agents button", {hasText: "Shell"}).first()[touch ? "tap" : "click"]();
    await page.fill("#cwd", "~/proj");
    await shot("new");
    await tap("#newbox .main");
    check(who, "a new shell", await until(async () => /[$#] *$/.test((await rows()).trim())), await rows());
    if (await page.getAttribute("#live", "aria-pressed") === "true") await tap("#live");
    await page.fill("#text", "for i in $(seq 200); do printf '\\e[%dmline %d\\e[0m ├──┤ 漢字\\n' $((31 + i % 6)) $i; done");
    await tap("#send");
    check(who, "output with scrollback", await until(async () => /line 1 .*line 200 /s.test(await rows())));
    check(who, "it follows the end", await until(() => page.evaluate(() => atEnd())));
    // keys as a program gets them: cat -v writes them out
    await page.fill("#text", "clear; stty -echo -icanon; cat -v"); await tap("#send"); await sleep(500);
    await tap("[data-key=BTab]"); await tap("#shift"); await tap("[data-key=Tab]"); await tap("#shift"); await tap("[data-key=Up]");
    await tap("#ctrl"); await tap("[data-key=Left]"); await tap("[data-key=Space]"); await tap("[data-key=Up]");
    check(who, "Shift-Tab by its button and by Shift, Shift-Up, Ctrl-Left, then plain again",
      await until(async () => (await rows()).includes("^[[Z^[[Z^[[1;2A^[[1;5D ^[[A")), await rows());
    await tap("[data-key=C-c]"); await sleep(200);
    await page.fill("#text", "stty sane; clear; for i in $(seq 200); do echo line $i; done"); await tap("#send");
    await until(async () => /line 1\n.*line 200/s.test(await rows()));
    await page.evaluate(() => { term.scrollTop = 0; });
    check(who, "scrolled up: a way back down", await until(() => page.locator("#down").isVisible()));
    await tap("#down");
    await shot("shell");
    await page.fill("#text", "sleep 100"); await tap("#send"); await sleep(400);
    await tap("[data-key=C-c]");
    check(who, "Ctrl-C", await until(async () => (await rows()).includes("^C")), await rows());

    await ctx.setOffline(true);
    await page.evaluate(() => es.dispatchEvent(new Event("error")));
    await page.fill("#text", "echo not lost"); await tap("#send");
    check(who, "offline: the message stays in the field", await until(async () => await page.inputValue("#text") === "echo not lost"));
    await ctx.setOffline(false);
    await tap("#send");
    check(who, "back online it is sent", await until(async () => (await rows()).includes("\nnot lost")), await rows());

    // a colleague with a link made at the desk, in a browser of their own
    const panel = tm("list-panes", "-s", "-t", "deck", "-F", "#{@adeck_role} #{pane_id}").match(/sidebar (%\d+)/)[1];
    const press = (...k) => tm("send-keys", "-t", panel, ...k);
    press("Escape"); press("/"); press("-l", "login"); press("Enter"); press("S"); press("w");
    const shared = await until(() => { try { const b = tm("show-buffer").trim(); return /#s=/.test(b) && b; } catch (e) { return ""; } });
    check(who, "the desk shows a link to share", shared && await until(() => deskScreen().includes("Share, to watch only")), deskScreen());
    const ctx2 = await browser.newContext({...options, ignoreHTTPSErrors: true}), mate = await ctx2.newPage();
    mate.on("pageerror", e => errors.push("guest: " + e));
    mate.on("console", m => { if (m.type() === "error" && !/401|404|DISCONNECTED/.test(m.text())) errors.push("guest: " + m.text()); });
    await mate.goto(shared);
    const seen = () => mate.locator("#rows").innerText();
    check(who, "guest: the link shows the session", await until(async () => (await seen()).includes("hello from the phone")), await mate.locator("body").innerText());
    check(who, "guest: no list, no keys, no field", !await mate.locator("#list").isVisible() && !await mate.locator("#keys").isVisible()
      && !await mate.locator("#say").isVisible() && !await mate.locator("#fit").isVisible() && !await mate.locator("#back").isVisible());
    check(who, "guest: it says so", /Fix the login bug/.test(await mate.innerText("#label")) && await mate.innerText("#watching") === "watching");
    check(who, "guest: the text has the width of the page", await mate.evaluate(() => { const r = term.getBoundingClientRect(); return r.left === 0 && Math.round(r.width) === innerWidth; }));
    check(who, "the desk sees who watches", await until(() => deskScreen().includes("[shared, 1 watching]"), 6000), deskScreen());
    press("q"); await sleep(300);
    const win = tm("list-panes", "-s", "-t", "deck", "-F", "#{pane_id} #{@adeck_key}").match(/(%\d+) claude:/)[1];
    tm("send-keys", "-t", win, "-l", "news for the team"); tm("send-keys", "-t", win, "Enter");
    check(who, "guest: what happens shows at once", await until(async () => (await seen()).includes("news for the team")), await seen());
    await mate.keyboard.type("intruder"); await mate.locator("#rows").click(); await mate.keyboard.press("Enter");
    await mate.evaluate(() => send({text: "intruder"}));
    await sleep(500);
    check(who, "guest: typing does nothing", !(await seen()).includes("intruder"));
    if (shots) await mate.screenshot({path: path.join(shots, `${who}-guest.png`)});
    await mate.reload();
    check(who, "guest: reloading keeps it", await until(async () => (await seen()).includes("news for the team")));
    press("-l", ":unshare"); press("Enter");
    check(who, "guest: taken back, it says so and shows nothing", await until(() => mate.locator("#waiting", {hasText: "no longer shared"}).isVisible())
      && !await mate.locator("#term").isVisible(), await mate.locator("body").innerText());
    await mate.reload();
    check(who, "guest: and the link is dead", await until(() => mate.locator("#waiting", {hasText: "does not work any more"}).isVisible()));

    press("-l", "S"); press("-l", "t");
    const writable = await until(() => { const b = tm("show-buffer").trim(); return b !== shared && b; });
    check(who, "the desk warns about a link to type with", await until(() => /Share, for typing[^]*run commands as you/.test(deskScreen().replace(/│.*/g, "").replace(/\s+/g, " "))), deskScreen());
    press("q");
    await mate.goto("about:blank"); await mate.goto(writable);
    check(who, "guest who may type: the field and the keys are there", await until(() => mate.locator("#say").isVisible()) && await mate.locator("#keys").isVisible()
      && !await mate.locator("#list").isVisible() && !await mate.locator("#fit").isVisible() && await mate.innerText("#watching") === "you can type");
    await until(async () => (await seen()).includes("news for the team"));
    const fieldHigh = () => mate.evaluate(() => $("text").getBoundingClientRect().height > 30);
    check(who, "and the field is as high as a line", await fieldHigh());
    press("-l", ":close 1"); press("Enter");
    check(who, "closed: it says so, and there is nothing to type with", await until(() => mate.locator("#waiting", {hasText: "was closed"}).isVisible())
      && !await mate.locator("#keys").isVisible() && !await mate.locator("#say").isVisible());
    await sleep(4000);
    check(who, "it stays closed, with one button", !sizes().includes("claude:") && (await mate.locator("button:visible").allInnerTexts()).join() === "Open it");
    if (shots) await mate.screenshot({path: path.join(shots, `${who}-closed.png`)});
    await mate.locator("#reopen").click();
    check(who, "the button opens it again", await until(async () => await mate.locator("#rows").isVisible() && (await seen()).includes("fake claude --resume")), await mate.locator("body").innerText() + deskScreen() + sizes());
    check(who, "with a field of the right height", await mate.locator("#keys").isVisible() && await fieldHigh());
    if (shots) await mate.screenshot({path: path.join(shots, `${who}-opened.png`)});
    press("-l", ":close " + tm("list-panes", "-s", "-t", "deck", "-F", "#{@adeck_key} #{@adeck_slot}").match(/^claude:\S+ (\d)/m)[1]); press("Enter");
    check(who, "closed once more", await until(() => mate.locator("#reopen").isVisible()) && !sizes().includes("claude:"), sizes());
    await mate.goto("about:blank"); await mate.goto(writable);
    check(who, "opening the link opens the session", await until(async () => await mate.locator("#rows").isVisible() && (await seen()).includes("fake claude --resume"))
      && await mate.locator("#keys").isVisible() && await until(() => deskScreen().includes("claude: Fix the login bug")), deskScreen());
    if (await mate.getAttribute("#live", "aria-pressed") === "true") await mate.locator("#live").click();
    await mate.fill("#text", "a friend writes"); await mate.locator("#send").click();
    check(who, "and it arrives, at the desk too", await until(async () => (await seen()).split("a friend writes").length === 3) && await until(() => deskScreen().includes("a friend writes")), await seen());
    await mate.locator("#live").click(); await mate.locator("#text").pressSequentially("live too", {delay: 20}); await mate.locator("[data-key=Enter]").click();
    check(who, "live as well", await until(async () => (await seen()).split("live too").length === 3), await seen());
    if (shots) await mate.screenshot({path: path.join(shots, `${who}-writer.png`)});
    press("-l", ":unshare"); press("Enter");
    check(who, "taken back: nothing to type with", await until(() => mate.locator("#waiting", {hasText: "no longer shared"}).isVisible()) && !await mate.locator("#say").isVisible());
    await ctx2.close();
    press("Escape");

    page.on("dialog", d => d.accept());
    await tap("#more");
    await shot("menu");
    await tap("[data-do=close]");
    check(who, "closing it", await until(() => !sizes().includes("shell:")), sizes());
    check(who, "no errors in the page", !errors.length, errors.join(" | "));
    await ctx.close();
  } catch (e) { check(who, "ran to the end", false, e.stack.split("\n").slice(0, 6).join("\n")); }
  finally {
    try { ot("kill-server"); } catch (e) { /* gone with the deck */ }
    srv.stdin.end();
    await new Promise(r => srv.once("exit", r));
  }
}

(async () => {
  const browser = await chromium.launch();
  await Promise.all([
    run("iphone", devices["iPhone 13"], browser),
    run("pixel", devices["Pixel 7"], browser),
    run("desktop", {viewport: {width: 1280, height: 800}}, browser)]);
  await browser.close();
  console.log(failed + " failed");
  process.exit(failed ? 1 : 0);
})();
