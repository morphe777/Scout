import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api } from "@/api";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/i18n";

function Card({
  title,
  intro,
  children,
}: {
  title: string;
  intro?: string;
  children: React.ReactNode;
}) {
  return (
    <main className="flex min-h-screen bg-sidebar items-center justify-center p-4">
      <div className="flex w-full max-w-sm flex-col gap-6 rounded-xl border bg-card p-6 shadow-sm">
        <div className="flex items-center gap-3">
          <img src="/icon.svg" alt="" className="size-8" />
          <h1 className="text-lg font-semibold">{title}</h1>
        </div>
        {intro && <p className="text-sm text-muted-foreground">{intro}</p>}
        {children}
      </div>
    </main>
  );
}

export function SetupPage() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const setup = useMutation({
    mutationFn: () => api("/setup", { method: "POST", body: { code, password } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["public"] }),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setMismatch(password !== confirm);
    if (password === confirm) setup.mutate();
  };
  return (
    <Card title={t("setup.title")} intro={t("setup.intro")}>
      <form className="flex flex-col gap-4" onSubmit={submit}>
        <div className="flex flex-col gap-2">
          <FieldLabel
            htmlFor="code"
            text={t("setup.code")}
            help={
              <Help
                title="setup.codeHelp.title"
                lines={["setup.codeHelp.line1", "setup.codeHelp.line2", "setup.codeHelp.line3"]}
              />
            }
          />
          <Input
            id="code"
            autoComplete="one-time-code"
            required
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoFocus
          />
        </div>
        <div className="flex flex-col gap-2">
          <FieldLabel
            htmlFor="password"
            text={t("setup.password")}
            help={
              <Help
                title="password.rules.title"
                lines={["password.rules.length", "password.rules.phrase"]}
              />
            }
          />
          <Input
            id="password"
            type="password"
            autoComplete="new-password"
            required
            minLength={12}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        <div className="flex flex-col gap-2">
          <FieldLabel htmlFor="confirm" text={t("setup.confirm")} />
          <Input
            id="confirm"
            type="password"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
        </div>
        {mismatch && (
          <p role="alert" className="text-sm text-destructive">
            {t("password.mismatch")}
          </p>
        )}
        <ErrorText error={setup.error} />
        <Button type="submit" disabled={setup.isPending}>
          {t("setup.submit")}
        </Button>
      </form>
    </Card>
  );
}

export function LoginPage() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: () => api("/login", { method: "POST", body: { password } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["public"] }),
  });
  return (
    <Card title={t("login.title")}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          login.mutate();
        }}
      >
        <div className="flex flex-col gap-2">
          <FieldLabel htmlFor="password" text={t("login.password")} />
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
          />
        </div>
        <ErrorText error={login.error} />
        <Button type="submit" disabled={login.isPending}>
          {t("login.submit")}
        </Button>
      </form>
    </Card>
  );
}
