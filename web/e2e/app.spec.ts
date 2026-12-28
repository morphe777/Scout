import { expect, type Page, test } from "@playwright/test";

const PASSWORD = "correct horse battery staple";

async function login(page: Page, path = "/") {
  await page.goto(path);
  await page.getByLabel("Mot de passe", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Se connecter" }).click();
  await expect(page.getByText(/^Scout \d+\.\d+\.\d+ · /)).toBeVisible();
}

const noOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test.describe
  .serial("key path", () => {
    test("first launch: password, models, engine", async ({ page }, info) => {
      test.skip(info.project.name !== "desktop", "the setup runs once");
      await page.goto("/");
      await page.getByLabel("Code à usage unique").fill(process.env.E2E_SETUP_CODE ?? "");
      await page.getByLabel("Mot de passe", { exact: true }).fill(PASSWORD);
      await page.getByLabel("Confirmer le mot de passe").fill(PASSWORD);
      await page.keyboard.press("Enter");
      await expect(page.getByRole("heading", { name: "Mise en route" })).toBeVisible();

      await page.getByRole("link", { name: "Administration" }).click();
      await page.getByRole("button", { name: "Ajouter un fournisseur" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Nom").fill("Fake");
      await dialog.getByLabel("Adresse de l'API").fill("http://llm.example.test/v1");
      await dialog.getByLabel("Clé d'API").fill("sk-fake");
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(dialog).toBeHidden();
      for (const [name, model, price] of [
        ["Modèle rapide", "fast-1", "0,1"],
        ["Modèle puissant", "smart-1", "3"],
      ]) {
        const form = page.locator("form", { has: page.getByRole("heading", { name }) });
        await expect(form.getByText("2 modèles proposés par le fournisseur")).toBeVisible();
        await form.getByLabel("Modèle", { exact: true }).fill(model);
        // The price of the provider is filled in.
        await expect(form.getByLabel("Prix en entrée", { exact: true })).toHaveValue(price);
        await form.getByRole("button", { name: "Enregistrer" }).click();
        await expect(form.getByText("Enregistré", { exact: true })).toBeVisible();
        await form.getByRole("button", { name: "Tester" }).click();
        await expect(form.getByText(/Ça marche/)).toBeVisible();
      }

      await page.getByRole("link", { name: "Moteurs", exact: true }).click();
      await expect(page.getByText(/Aucun moteur web n'est prêt/)).toBeVisible();
      await page.getByRole("button", { name: "Réglages de SearXNG" }).click();
      await page.getByLabel("Adresse").fill("http://searxng.example.test");
      await page.getByRole("button", { name: "Enregistrer" }).click();
      await expect(page.getByText(/Aucun moteur web n'est prêt/)).toBeHidden();
      // « Prêt » only once it has answered.
      const row = page.getByRole("listitem").filter({ hasText: "SearXNG" });
      await expect(row.getByText("À tester", { exact: true })).toBeVisible();
      await page.getByRole("button", { name: "Tester" }).click();
      await expect(page.getByText("Ça marche : 3 résultats.")).toBeVisible();
      await expect(row.getByText("Prêt", { exact: true })).toBeVisible();
      await page.getByRole("button", { name: "Réglages de SearXNG" }).click();

      // The fake world answers, but it is not Browserless.
      await page.getByRole("button", { name: "Réglages de Browserless" }).click();
      const browser = page.getByRole("listitem").filter({ hasText: "Browserless" });
      await browser.getByLabel("Adresse").fill("http://browserless.example.test");
      await browser.getByRole("button", { name: "Enregistrer" }).click();
      await expect(browser.getByText("À tester", { exact: true })).toBeVisible();
      await browser.getByRole("button", { name: "Tester" }).click();
      await expect(browser.getByRole("alert")).toContainText("réponse inattendue");
      await expect(browser.getByText("En échec", { exact: true })).toBeVisible();
    });

    test("spending cap: a figure, then unlimited", async ({ page }) => {
      await login(page, "/administration");
      const card = page.locator("form", { has: page.getByLabel("Par mois", { exact: true }) });
      const unlimited = card.getByRole("switch", { name: "Illimité" }).nth(1);
      await unlimited.click();
      await card.getByRole("button", { name: "Enregistrer" }).click();
      await expect(card.getByText("Enregistré", { exact: true })).toBeVisible();
      await page.reload();
      await expect(unlimited).toBeChecked();
      await expect(card.getByLabel("Par mois", { exact: true })).toBeDisabled();
      await unlimited.click();
      await card.getByLabel("Par mois", { exact: true }).fill("12,5");
      await card.getByRole("button", { name: "Enregistrer" }).click();
      await expect(card.getByText("Enregistré", { exact: true })).toBeVisible();
      await page.goto("/spending");
      await expect(page.getByText("sur un plafond de 12,50 €")).toBeVisible();
    });

    test("rate of the dollar: read from the bank, then typed", async ({ page }) => {
      await login(page, "/administration");
      const card = page.locator("form", { has: page.getByLabel("Valeur d'un dollar") });
      const rate = card.getByLabel("Valeur d'un dollar", { exact: true });
      const daily = card.getByRole("switch", { name: "Mettre à jour chaque jour" });
      await expect(daily).toBeChecked();
      await expect(rate).toBeDisabled();
      await expect(rate).toHaveValue("0,935");
      await expect(card.getByText("Cours de la BCE du 24/12/2026")).toBeVisible();
      await daily.click();
      await rate.fill("0,9");
      await card.getByRole("button", { name: "Enregistrer" }).click();
      await expect(card.getByText("Enregistré", { exact: true })).toBeVisible();
      await page.reload();
      await expect(rate).toHaveValue("0,9");
      await expect(card.getByText("Taux saisi à la main")).toBeVisible();
      await card.getByRole("button", { name: "Mettre à jour", exact: true }).click();
      await expect(rate).toHaveValue("0,935");
      await rate.fill("0,9");
      await card.getByRole("button", { name: "Enregistrer" }).click();
      await expect(card.getByText("Taux saisi à la main")).toBeVisible();
      await daily.click();
      await card.getByRole("button", { name: "Enregistrer" }).click();
      await expect(rate).toHaveValue("0,935");
      await expect(card.getByText("Cours de la BCE du 24/12/2026")).toBeVisible();
    });

    test("a research, from the request to the sources", async ({ page }) => {
      await login(page);
      await page
        .getByLabel("Que veux-tu savoir ?")
        .fill("Where to buy the Widget X200 at the best price?");
      await page
        .getByLabel("Profil de recherche", { exact: true })
        .selectOption({ label: "Meilleur prix" });
      expect(await noOverflow(page)).toBe(true);
      await page.getByRole("button", { name: "Lancer la recherche" }).click();
      await expect(page.getByText("En cours", { exact: true })).toBeVisible();
      await expect(page.getByText("Terminée")).toBeVisible({ timeout: 20_000 });
      await expect(page.getByText("Cheap shop has the lowest price.")).toBeVisible();
      expect(await noOverflow(page)).toBe(true);

      await page.getByRole("button", { name: "Voir la source 1", exact: true }).first().click();
      await expect(page.getByRole("dialog").getByText("Fiabilité")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toBeHidden();

      await page.getByRole("tab", { name: /Offres/ }).click();
      const download = page.waitForEvent("download");
      await page.getByRole("link", { name: "CSV" }).click();
      expect((await download).suggestedFilename()).toMatch(/\.csv$/);

      await page.getByRole("tab", { name: "Déroulé" }).click();
      await expect(page.getByRole("heading", { name: "Méthode" })).toBeVisible();
      await expect(page.getByText(/requêtes en 2 passages/)).toBeVisible();
      expect(await noOverflow(page)).toBe(true);

      await page.getByRole("tab", { name: "Rapport" }).click();
      const research = page.url();
      await page.getByRole("link", { name: /^Lancer la recherche : / }).click();
      await expect(page.getByLabel("Que veux-tu savoir ?")).toHaveValue(
        "Watch the price in January",
      );
      await page.goto(research);
      await page.getByLabel("Ta question").fill("Which one is the fastest?");
      await page.getByRole("button", { name: "Demander" }).click();
      await expect(page.getByText("Which one is the fastest?")).toBeVisible();

      await page.getByRole("button", { name: "Supprimer" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Supprimer" }).click();
      await expect(page.getByRole("heading", { name: "Recherches" })).toBeVisible();
    });

    test("a cap too low, then raised", async ({ page }, info) => {
      await login(page);
      await page.getByLabel("Que veux-tu savoir ?").fill("Widget X200, cheapest");
      await page
        .getByLabel("Profil de recherche", { exact: true })
        .selectOption({ label: "Meilleur prix" });
      await page.getByRole("button", { name: "Contexte et options" }).click();
      await page.getByLabel("Projet", { exact: true }).fill(`Atelier ${info.project.name}`);
      await page.getByRole("switch", { name: /^(Illimité|Plafond général)/ }).click();
      await page.getByLabel("Plafond de cette recherche", { exact: true }).fill("0,0001");
      await page.getByRole("button", { name: "Lancer la recherche" }).click();
      // Refused before any spending, with the least it takes.
      await expect(page.getByRole("alert")).toContainText(/il faut au moins \d+,\d+\s€/);
      await page.getByLabel("Plafond de cette recherche", { exact: true }).fill("5");
      await page.getByRole("button", { name: "Lancer la recherche" }).click();
      await expect(page).toHaveURL(/\/researches\/\w+/);
      await expect(page.getByText("Terminée")).toBeVisible({ timeout: 20_000 });
      await expect(page.getByText(/^Fin de la collecte au passage \d sur \d/)).toBeVisible();
      await page.goto("/researches");
      await page
        .getByLabel("Projet", { exact: true })
        .selectOption({ label: `Atelier ${info.project.name}` });
      await expect(page.getByText("1 sur 1")).toBeVisible();

      // The whole project: its totals, a question, and the research behind a source.
      await page.getByRole("link", { name: "Voir le projet" }).click();
      await expect(
        page.getByRole("heading", { name: `Atelier ${info.project.name}` }),
      ).toBeVisible();
      await expect(page.getByRole("heading", { name: "Recherches (1)" })).toBeVisible();
      await page.getByLabel("Ta question").fill("Which shop is the cheapest?");
      await page.getByRole("button", { name: "Demander" }).click();
      await expect(page.getByText("Both say so")).toBeVisible();
      await page.getByRole("button", { name: "Voir la source 1", exact: true }).click();
      expect(await noOverflow(page)).toBe(true);
      await page
        .getByRole("listitem")
        .getByRole("link", { name: "Best offer for the Widget X200" })
        .first()
        .click();
      await expect(page.getByRole("tab", { name: "Rapport" })).toBeVisible();
    });

    test("a watch: created, run, paused, deleted", async ({ page }, info) => {
      const name = `Prix ${info.project.name}`;
      await login(page, "/watches");
      await page.getByRole("button", { name: "Nouvelle veille" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Nom").fill(name);
      await dialog.getByLabel("Que veux-tu savoir ?").fill("Best price for the Widget X200");
      await dialog
        .getByLabel("Profil de recherche", { exact: true })
        .selectOption({ label: "Meilleur prix" });
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(dialog).toBeHidden();
      expect(await noOverflow(page)).toBe(true);
      await page.getByRole("button", { name: "Lancer maintenant" }).click();
      await expect(page.getByText("Terminée")).toBeVisible({ timeout: 20_000 });
      await page.goto("/watches");
      await page.getByRole("switch", { name: `Activer la veille ${name}` }).click();
      await expect(page.getByText("En pause")).toBeVisible();
      await page.getByRole("button", { name: "Supprimer" }).click();
      await dialog.getByRole("button", { name: "Supprimer" }).click();
      await expect(page.getByText(name)).toHaveCount(0);
    });

    test("a token: shown once, then revoked", async ({ page }, info) => {
      const name = `Agent ${info.project.name}`;
      await login(page, "/access");
      await page.getByRole("button", { name: "Nouveau jeton" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Nom").fill(name);
      await dialog.getByRole("button", { name: "Créer le jeton" }).click();
      const token = (await dialog.locator("pre").first().innerText()).trim();
      const me = (t: string) =>
        page.request.fetch("/api/me", { headers: { Authorization: `Bearer ${t}` } });
      expect((await me(token)).status()).toBe(200);
      expect(await noOverflow(page)).toBe(true);
      await dialog.getByRole("button", { name: "J'ai copié le jeton" }).click();
      await expect(page.getByText(token)).toHaveCount(0);
      await page.getByRole("button", { name: `Modifier ${name}` }).click();
      await dialog.getByText("Lire", { exact: true }).click();
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(dialog).toBeHidden();
      expect((await (await me(token)).json()).access).toBe("read");
      await page.getByRole("button", { name: `Renouveler ${name}` }).click();
      await dialog.getByRole("button", { name: "Renouveler" }).click();
      await expect(dialog.getByText("Jeton créé")).toBeVisible();
      const renewed = (await dialog.locator("pre").first().innerText()).trim();
      expect((await me(token)).status()).toBe(401);
      expect((await me(renewed)).status()).toBe(200);
      await dialog.getByRole("button", { name: "J'ai copié le jeton" }).click();
      await page.getByRole("button", { name: `Révoquer ${name}` }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Révoquer" }).click();
      await expect(page.getByText(name)).toHaveCount(0);
      expect((await me(renewed)).status()).toBe(401);
    });

    test("a model for one type of call, a backup, then a confidential research", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the settings are shared");
      await login(page, "/administration");
      const dialog = page.getByRole("dialog");
      await page.getByRole("button", { name: "Modifier : Lecture" }).click();
      await dialog.getByRole("switch", { name: /^Un modèle propre à ce type/ }).click();
      await dialog.locator("#own-model").fill("smart-1");
      await expect(dialog.locator("#own-input")).toHaveValue("3");
      await dialog.getByRole("switch", { name: /^Un modèle de secours/ }).click();
      await dialog.locator("#backup-model").fill("fast-1");
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(dialog).toBeHidden();
      await expect(page.getByText("smart-1 (Fake)", { exact: true })).toBeVisible();
      await expect(page.getByText("Secours : fast-1 (Fake)")).toBeVisible();

      // The checker must not be the writer.
      const alert = page.getByText(/Le contrôle et la rédaction utilisent le même modèle/);
      await expect(alert).toBeHidden();
      await page.getByRole("button", { name: "Modifier : Contrôle" }).click();
      await dialog.getByRole("switch", { name: /^Un modèle propre à ce type/ }).click();
      await dialog.locator("#own-model").fill("smart-1");
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(alert).toBeVisible();
      await page.getByRole("button", { name: "Modifier : Contrôle" }).click();
      await dialog.getByRole("switch", { name: /^Un modèle propre à ce type/ }).click();
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(alert).toBeHidden();

      // Confidential: refused, then allowed once the provider is trusted.
      const start = async () => {
        await page.goto("/");
        await page.getByLabel("Que veux-tu savoir ?").fill("Widget X200 confidentiel");
        await page.getByRole("button", { name: "Contexte et options" }).click();
        await page.getByRole("switch", { name: /^Recherche confidentielle/ }).click();
        await page.getByRole("button", { name: "Lancer la recherche" }).click();
      };
      await start();
      await expect(page.getByText(/Recherche confidentielle impossible/)).toBeVisible();
      await page.goto("/administration");
      await page.getByRole("button", { name: "Modifier", exact: true }).first().click();
      await dialog.getByRole("switch", { name: /^Autorisé pour les recherches/ }).click();
      await dialog.getByRole("button", { name: "Enregistrer" }).click();
      await expect(dialog).toBeHidden();
      await start();
      await expect(page.getByText("Confidentielle", { exact: true })).toBeVisible();
      await expect(page.getByText("Terminée", { exact: true })).toBeVisible({ timeout: 30_000 });
      await page.goto("/spending");
      await expect(page.getByRole("heading", { name: "Par type d'appel d'IA" })).toBeVisible();
    });

    test("a profile: an exception, never saved without the profile", async ({ page }, info) => {
      const name = `Exception ${info.project.name}`;
      await login(page, "/profiles/best_price");
      await page.getByRole("link", { name: "Dupliquer" }).click();
      await page.getByLabel("Nom", { exact: true }).fill(name);
      await page.getByRole("button", { name: "Modifier : Rédaction" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByRole("switch", { name: /^Un autre modèle pour ce profil/ }).click();
      await dialog.locator("#own-model").fill("smart-1");
      expect(await noOverflow(page)).toBe(true);
      await dialog.getByRole("button", { name: "Appliquer" }).click();
      await expect(dialog).toBeHidden();
      // Still on the form: the window did not send it.
      await expect(page.getByLabel("Nom", { exact: true })).toHaveValue(name);
      await page.getByRole("button", { name: "Enregistrer" }).click();
      await page.getByRole("link", { name }).click();
      await expect(page.getByText("smart-1 (Fake)")).toBeVisible();
      await page.getByRole("button", { name: "Supprimer", exact: true }).click();
      await dialog.getByRole("button", { name: "Supprimer" }).click();
      await expect(page.getByRole("link", { name })).toHaveCount(0);
    });

    test("a profile: copied, changed, deleted", async ({ page }, info) => {
      const name = `Vinyles ${info.project.name}`;
      await login(page, "/profiles/best_price");
      await page.getByRole("link", { name: "Dupliquer" }).click();
      await expect(page.getByLabel("Nom", { exact: true })).toHaveValue("Meilleur prix (copie)");
      await page.getByLabel("Nom", { exact: true }).fill(name);
      await page
        .getByLabel("Sites à privilégier", { exact: true })
        .fill("https://www.discogs.com/fr\ncdandlp.com");
      await expect(page.getByRole("switch", { name: /^Contrôler le rapport/ })).toBeChecked();
      await page.getByRole("switch", { name: /^Suivre les liens/ }).click();
      await page.getByRole("button", { name: "Ajouter une colonne" }).click();
      await page.getByLabel("Nom de la colonne 11", { exact: true }).fill("État du disque");
      expect(await noOverflow(page)).toBe(true);
      await page.getByRole("button", { name: "Enregistrer" }).click();
      await page.getByRole("link", { name }).click();
      await expect(page.getByLabel("Sites à privilégier", { exact: true })).toHaveValue(
        "discogs.com\ncdandlp.com",
      );
      await expect(page.getByLabel("Nom de la colonne 11", { exact: true })).toHaveValue(
        "État du disque",
      );
      await expect(page.getByRole("switch", { name: /^Suivre les liens/ })).toBeChecked();
      await page.getByRole("button", { name: "Supprimer", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Supprimer" }).click();
      await expect(page.getByRole("heading", { name: "Profils" })).toBeVisible();
      await expect(page.getByRole("link", { name })).toHaveCount(0);
    });
  });
