# search-insights-mcp

Serwer MCP (FastMCP/stdio), który łączy w jednym miejscu dane o widoczności i jakości serwisu:

- **Google Search Console**: zapytania, strony, indeksowanie, mapy witryn;
- **Google Analytics 4**: dowolne raporty i ruch z asystentów AI;
- **PageSpeed Insights**: Lighthouse i dane CrUX dla konkretnego adresu;
- **Chrome UX Report**: Core Web Vitals od prawdziwych użytkowników i ich historia.

Bazuje na [stroniarz/gsc-mcp](https://github.com/stroniarz/gsc-mcp) autorstwa Michała Cholewskiego (MIT), rozszerzonym o GA4, PageSpeed i CrUX.

## Narzędzia

| Narzędzie | Co robi |
|---|---|
| `gsc_list_sites` | usługi GSC dostępne dla zalogowanego konta |
| `gsc_search_analytics` | Search Analytics API: zapytania, strony, daty, urządzenia, kraje, z filtrami |
| `gsc_inspect_url` | URL Inspection API: status indeksu, dane strukturalne, rich results |
| `gsc_list_sitemaps` | przesłane mapy witryn i ich status |
| `gsc_compare_periods` | porównanie dwóch okresów, np. przed i po wdrożeniu |
| `ga4_list_properties` | usługi GA4 dostępne dla zalogowanego konta |
| `ga4_run_report` | GA4 Data API: dowolne metryki i wymiary, filtry, sortowanie |
| `ga4_ai_traffic` | sesje z asystentów AI (ChatGPT, Perplexity, Gemini, Copilot, Claude…) wg źródła, strony docelowej lub dnia, z udziałem w całym ruchu |
| `psi_run` | PageSpeed Insights: wyniki Lighthouse, metryki laboratoryjne, dane CrUX strony i domeny, audyty do poprawy |
| `crux_query` | Chrome UX Report: p75 Core Web Vitals z 28 dni albo tygodniowa historia |

## Uwierzytelnianie

| Źródło | Sposób |
|---|---|
| GSC, GA4 | OAuth2 (jednorazowe logowanie w przeglądarce, refresh token w `~/.config/search-insights-mcp/oauth-tokens.json`) albo Service Account (`SEARCH_INSIGHTS_AUTH=sa`) |
| PageSpeed, CrUX | jeden klucz API w `~/.config/search-insights-mcp/api-key` albo `SEARCH_INSIGHTS_API_KEY` |

### Google Cloud (jednorazowo)

1. W jednym projekcie włącz: **Google Search Console API**, **Google Analytics Data API**, **Google Analytics Admin API**, **PageSpeed Insights API**, **Chrome UX Report API**.
2. **Google Auth Platform → Branding**: nazwa aplikacji, e-mail, strona główna i polityka prywatności (wymagane do publikacji). Bez logo, bo logo wymusza weryfikację.
3. **Audience → Publish app** („In production”). W trybie „Testing” refresh token wygasa po 7 dniach.
4. **Clients → Create client → Desktop app**, pobierz JSON.
5. **Credentials → Create credentials → API key**, ogranicz do PageSpeed Insights API i Chrome UX Report API.

### Lokalnie

```sh
mkdir -p ~/.config/search-insights-mcp
mv ~/Downloads/client_secret_*.json ~/.config/search-insights-mcp/oauth-client.json
pbpaste > ~/.config/search-insights-mcp/api-key   # klucz API ze schowka
chmod 600 ~/.config/search-insights-mcp/*
```

Pierwsze wywołanie narzędzia GSC lub GA4 otworzy przeglądarkę. Przy ostrzeżeniu „Google hasn't verified this app” wybierz Advanced → Go to … Token sprzed dodania nowego zakresu wymusza jednorazowe ponowne logowanie.

## Instalacja

```sh
uv venv && uv pip install -e .
claude mcp add --scope user search-insights -- "$PWD/.venv/bin/search-insights-mcp"
```

## Zmienne środowiskowe

| Zmienna | Domyślnie |
|---|---|
| `SEARCH_INSIGHTS_AUTH` | `oauth` (albo `sa`) |
| `SEARCH_INSIGHTS_OAUTH_CLIENT` | `~/.config/search-insights-mcp/oauth-client.json` |
| `SEARCH_INSIGHTS_OAUTH_TOKENS` | `~/.config/search-insights-mcp/oauth-tokens.json` |
| `SEARCH_INSIGHTS_SA_KEY` | `~/.config/search-insights-mcp/sa-key.json` |
| `SEARCH_INSIGHTS_API_KEY` / `SEARCH_INSIGHTS_API_KEY_FILE` | `~/.config/search-insights-mcp/api-key` |

## Licencja

MIT, zobacz [LICENSE](LICENSE).
