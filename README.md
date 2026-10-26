# search-insights-mcp

Serwer MCP (FastMCP/stdio), który łączy w jednym miejscu dane o widoczności i jakości serwisu:

- **Google Search Console**: zapytania, strony, indeksowanie, mapy witryn;
- **Google Analytics 4**: dowolne raporty i ruch z asystentów AI;
- **PageSpeed Insights**: Lighthouse i dane CrUX dla konkretnego adresu;
- **Chrome UX Report**: Core Web Vitals od prawdziwych użytkowników i ich historia;
- **HAR**: waga strony, prefetch i zasoby zewnętrzne zmierzone w Chrome w stałych warunkach.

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
| `har_capture` | N wejść na stronę w Chrome bez cache i bez przewijania: żądania i transfer wg typów, prefetch, zasoby zewnętrzne, pobrane obrazy, nagłówki cache, LCP/FCP/CLS, mediany; zapisuje surowe pliki HAR |
| `har_analyze` | podsumowanie pliku HAR (także z eksportu Chrome DevTools) i porównanie z plikiem bazowym, np. przed i po wdrożeniu |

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

Narzędzia HAR wymagają opcjonalnej zależności z Playwright:

```sh
uv pip install -e '.[browser]'
```

Domyślnie używają zainstalowanego Google Chrome (`browser_channel="chrome"`), więc nie trzeba pobierać osobnej przeglądarki. Dla `browser_channel="chromium"` uruchom najpierw `.venv/bin/playwright install chromium`.

### Warunki pomiaru HAR

- Każde wejście to nowy kontekst przeglądarki z wyłączonym cache, bez przewijania, a zapis trwa `wait_s` sekund od startu nawigacji (domyślnie 7 s).
- `device="desktop"` to 1440×900 przy DPR 2 i user agent Chrome na macOS; `device="mobile"` to Pixel 7. Rozmiar okna decyduje o tym, które linki trafią do prefetchu i które leniwe obrazy pobiorą się bez przewijania, więc porównuj tylko pomiary z tym samym `viewport` i `wait_s`.
- Wykrywanie prefetchu jest dopasowane do Next.js: nagłówki `purpose` / `sec-purpose` oraz `prefetch` i `loadRoute` w stosie inicjatora.
- `server_wait_ms.initial_static_median` to mediana czasu odpowiedzi serwera dla CSS i JS z pierwszej sekundy ładowania. Jeśli jest wyraźnie wyższa niż w pomiarze bazowym, czasy z tego pomiaru są zawyżone przez serwer, a nie przez kod.
- Pliki HAR trafiają do `~/.cache/search-insights-mcp/har`, chyba że podasz `output_dir`.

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
