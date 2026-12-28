// Screenshots of every page, to look at the interface. Server: tests/fake_app.py --seed.
// node e2e/shots.mjs <output folder> [base url]
import { chromium, devices } from "@playwright/test";

const out = process.argv[2] ?? "shots";
const base = process.argv[3] ?? "http://localhost:4648";
const browser = await chromium.launch();
const views = {
  desktop: { viewport: { width: 1280, height: 900 } },
  dark: { viewport: { width: 1280, height: 900 }, colorScheme: "dark" },
  phone: {
    ...devices["iPhone 13"],
    viewport: { width: 375, height: 812 },
    defaultBrowserType: undefined,
  },
};
await Promise.all(
  Object.entries(views).map(async ([name, options]) => {
    const context = await browser.newContext({ locale: "fr-FR", ...options });
    const page = await context.newPage();
    page.on("console", (m) => m.type() === "error" && console.log(name, page.url(), m.text()));
    page.on("pageerror", (e) => console.log(name, page.url(), String(e)));
    const shot = async (file) => {
      await page.waitForLoadState("networkidle");
      const wide = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      if (wide) console.log(name, file, "OVERFLOWS");
      await page.screenshot({ path: `${out}/${name}-${file}.png`, fullPage: true });
    };
    await page.goto(base);
    await shot("login");
    await page.getByLabel("Mot de passe").fill("correct horse battery");
    await page.keyboard.press("Enter");
    await page.getByRole("heading", { name: "Nouvelle recherche" }).waitFor();
    await shot("home");
    const list = await (await page.request.get(`${base}/api/researches`)).json();
    for (const r of list.items) {
      await page.goto(`${base}/researches/${r.id}`);
      await shot(`research-${r.profile_id}-${r.status}-${r.id.slice(0, 2)}`);
      if (r.status !== "completed") continue;
      for (const tab of await page.getByRole("tab").all()) {
        const text = await tab.innerText();
        await tab.click();
        await shot(`research-${r.profile_id}-tab-${text.split(" ")[0].toLowerCase()}`);
      }
      await page.getByRole("tab", { name: /Sources/ }).click();
      await page.getByRole("button", { name: "Voir la source 1", exact: true }).click();
      await page.screenshot({ path: `${out}/${name}-source.png` });
    }
    for (const path of [
      "researches",
      "watches",
      "profiles",
      "profiles/best_price",
      "engines",
      "spending",
      "project?name=Workshop",
      "access",
      "administration",
    ]) {
      await page.goto(`${base}/${path}`);
      await shot(path.replace(/\W+/g, "-"));
    }
    await page.goto(`${base}/access`);
    await page.getByRole("button", { name: "Nouveau jeton" }).click();
    await page.screenshot({ path: `${out}/${name}-token.png` });
    await page.goto(`${base}/watches`);
    await page.getByRole("button", { name: "Nouvelle veille" }).click();
    await page.getByRole("button", { name: "Contexte et options" }).click();
    await page.screenshot({ path: `${out}/${name}-watch.png` });
    await page.goto(`${base}/spending`);
    await page.getByRole("button", { name: "Plafond mensuel de Workshop" }).click();
    await page.screenshot({ path: `${out}/${name}-project-cap.png` });
    const cut = list.items.find((r) => r.status === "partial" && r.query.includes("X500"));
    if (cut) {
      await page.goto(`${base}/researches/${cut.id}`);
      await page.getByRole("button", { name: "Reprendre" }).click();
      await page.screenshot({ path: `${out}/${name}-resume.png` });
    }
    await context.close();
  }),
);
await browser.close();
