"""Who may call what: the single list. A route that is not here answers to nobody.

R-50  session = the person in the interface: everything.
      read token = "read" routes. write token = "read" and "write" routes.
      Settings, keys, tokens and deletions are for the person only ("ui").
R-51  A revoked token stops at once, and so do its researches.
R-52  A token acts (answer, finish, cancel, resume) on its own researches only.
R-53  A confidential research is read by the person and by the token that started it, nobody else:
      another agent could send it to a provider that is not trusted. The others are told that it
      exists where a total would be wrong without it, never what it says.
"""

PUBLIC = "public"
READ = "read"
WRITE = "write"
UI = "ui"

ACCESS: dict[tuple[str, str], str] = {
    ("GET", "/api/health"): PUBLIC,
    ("GET", "/api/public"): PUBLIC,
    ("POST", "/api/setup"): PUBLIC,
    ("POST", "/api/login"): PUBLIC,
    ("POST", "/api/logout"): PUBLIC,
    # researches
    ("GET", "/api/me"): READ,
    ("GET", "/api/researches"): READ,
    ("GET", "/api/projects"): READ,
    ("PUT", "/api/projects"): UI,
    ("GET", "/api/projects/detail"): READ,
    ("GET", "/api/projects/records"): READ,
    ("POST", "/api/projects/questions"): WRITE,
    ("GET", "/api/researches/{research_id}"): READ,
    ("GET", "/api/researches/{research_id}/report"): READ,
    ("GET", "/api/researches/{research_id}/sources"): READ,
    ("GET", "/api/researches/{research_id}/records"): READ,
    ("POST", "/api/researches"): WRITE,
    ("POST", "/api/researches/{research_id}/answer"): WRITE,
    ("POST", "/api/researches/{research_id}/finish"): WRITE,
    ("POST", "/api/researches/{research_id}/cancel"): WRITE,
    ("POST", "/api/researches/{research_id}/resume"): WRITE,
    ("POST", "/api/researches/{research_id}/questions"): WRITE,
    ("DELETE", "/api/researches/{research_id}"): UI,
    ("POST", "/api/search"): WRITE,
    ("POST", "/api/read"): WRITE,
    # profiles
    ("GET", "/api/profiles"): READ,
    ("GET", "/api/profiles/{profile_id}"): READ,
    ("POST", "/api/profiles"): UI,
    ("PUT", "/api/profiles/{profile_id}"): UI,
    ("PUT", "/api/profiles/{profile_id}/enabled"): UI,
    ("DELETE", "/api/profiles/{profile_id}"): UI,
    # watches: they spend on their own, only the person sets them
    ("GET", "/api/watches"): READ,
    ("POST", "/api/watches"): UI,
    ("PUT", "/api/watches/{watch_id}"): UI,
    ("POST", "/api/watches/{watch_id}/run"): UI,
    ("DELETE", "/api/watches/{watch_id}"): UI,
    # settings
    ("GET", "/api/info"): UI,
    ("GET", "/api/changelog"): UI,
    ("GET", "/api/dashboard"): UI,
    ("GET", "/api/spending"): UI,
    ("GET", "/api/settings"): UI,
    ("PUT", "/api/settings"): UI,
    ("PUT", "/api/settings/language"): UI,
    ("POST", "/api/settings/rate/update"): UI,
    ("POST", "/api/settings/webhook/test"): UI,
    ("GET", "/api/connectors"): UI,
    ("PUT", "/api/connectors/{connector_id}"): UI,
    ("POST", "/api/connectors/{connector_id}/test"): UI,
    ("GET", "/api/providers"): UI,
    ("POST", "/api/providers"): UI,
    ("PUT", "/api/providers/{provider_id}"): UI,
    ("DELETE", "/api/providers/{provider_id}"): UI,
    ("GET", "/api/providers/{provider_id}/models"): UI,
    ("POST", "/api/models/test"): UI,
    ("GET", "/api/tokens"): UI,
    ("POST", "/api/tokens"): UI,
    ("PUT", "/api/tokens/{token_id}"): UI,
    ("POST", "/api/tokens/{token_id}/renew"): UI,
    ("DELETE", "/api/tokens/{token_id}"): UI,
    ("POST", "/api/password"): UI,
}


def allowed(level: str, token_access: str) -> bool:
    return level in (PUBLIC, READ) or (level == WRITE and token_access == "write")  # noqa: S105
