# Voice-control-agent dla Windows

Wersja testowa projektu [Freefall](https://github.com/walidboulanouar/freefall) dla Windows 10 (od wersji 1607) i Windows 11 x64. Wymaga zwykłej, odblokowanej sesji pulpitu. Nie uruchamiaj jako administrator.

## Pierwsze uruchomienie

1. Gotowy pakiet znajdziesz w [GitHub Actions](https://github.com/aievolutionpl/Voice-control-agent/actions/workflows/windows.yml?query=branch%3Amain). Po zalogowaniu otwórz ostatni udany przebieg dla gałęzi `main`, pobierz plik z sekcji **Artifacts** i rozpakuj archiwum zewnętrzne. Rozpakuj cały plik `Voice-control-agent-Windows-x64.zip` do własnego katalogu, np. `C:\Voice-control-agent`. Zostaw folder `runtime` obok `Voice-control-agent.exe`. Paczka zawiera Pythona i biblioteki. Plik EXE jest niepodpisany.
2. Otwórz `Voice-control-agent.exe` i wybierz **Uruchom demo**. Demo pobiera obraz jednego monitora i symuluje ustalone działania lokalnie. Nie wymaga sieci ani klucza API.
3. Wybierz **OpenRouter**, wklej [klucz API](https://openrouter.ai/keys) i kliknij **Sprawdź API**. W polu **Model** wybierz model z obsługą obrazu. Możesz zostawić `google/gemini-3.1-flash-lite`, jeśli jest dostępny na Twoim koncie. Inne możliwości opisano niżej.
4. Wybierz ekran, wpisz zadanie, np. „Wpisz słowo Cześć w otwartym Notatniku i nie zapisuj pliku”, i kliknij **Pokaż plan**. Okno zminimalizuje się na czas zadania. Po powrocie przejrzyj plan. Przy ponownym uruchomieniu model utworzy nowy plan na podstawie aktualnego obrazu. Polecenia i dziennik techniczny są po angielsku.
5. Aby wykonać zadanie, zaznacz **Steruj myszą i klawiaturą**, kliknij **Wykonaj** i potwierdź. Po każdym uruchomieniu aplikacja wraca do symulacji. Sterowanie dotyczy aktywnego okna. Numer monitora ogranicza obraz, ale nie ogranicza działania skrótów klawiaturowych.

**Przerwanie zadania** — naciśnij Esc dwukrotnie w ciągu sekundy. Podczas sterowania sam ruch myszy lub klawisz również zatrzymuje zadanie, poza oknem potwierdzania. Jeśli takie okno pozostaje otwarte, wybierz „Nie”. Odmowa, brak odpowiedzi przez 60 sekund lub zmiana docelowego okna albo pola przy potwierdzaniu przerywa zadanie. Uruchomienie sterowania wymaga działającego monitora wejścia.

**Dyktowanie** — po wybraniu OpenRouter kliknij **Dyktuj · OpenRouter**. Ten sam klucz służy do transkrypcji przez model `elevenlabs/scribe-v2`. Przy pozostałych dostawcach przycisk **Dyktuj · OpenAI** korzysta z klucza OpenAI. Po potwierdzeniu aplikacja wysyła jedną wypowiedź do wybranej usługi. Transkrypcja może być dodatkowo płatna. Mów po pojawieniu się napisu „Słucham…”. Po krótkiej pauzie sprawdź tekst przed uruchomieniem. Do dyktowania przez OpenAI przy modelu innym niż OpenAI ustaw osobną zmienną `OPENAI_API_KEY`. W ustawieniach prywatności Windows zezwól aplikacjom klasycznym na dostęp do mikrofonu.

## Jak podłączyć model lub agenta

- **OpenRouter** — przycisk **Sprawdź API** bez klucza pobiera publiczną listę modeli. Z kluczem sprawdza również jego ważność. Ten test korzysta z `/key` i `/models`, bez zrzutu ekranu i bez wywołania modelu. Dopiero **Pokaż plan** wykonuje zapytanie do modelu. Przy błędzie 401 sprawdź klucz, przy 402 stan środków, a przy 429 odczekaj i ponów próbę. Możesz też ustawić zmienną `OPENROUTER_API_KEY` przed otwarciem aplikacji.
- **Ollama i LM Studio** — uruchom lokalny serwer z modelem wizyjnym. Wpisz jego identyfikator, np. `gemma3` dla Ollamy. Jeśli obraz ma zostać na komputerze, użyj lokalnego adresu i lokalnej oceny decyzji. Wpisz zadanie ręcznie.
- **Własny agent** — podaj identyfikator modelu i bazowy adres API zgodnego z OpenAI Chat Completions, np. `http://localhost:8000/v1`. Zdalny serwer musi korzystać z HTTPS. Program dodaje `/chat/completions`. Serwer musi przyjmować obrazy i zwracać komendy tekstowe w strumieniu SSE lub w odpowiedzi JSON. Jeśli potrzebuje klucza, wklej go w oknie po wybraniu tego dostawcy.
- **Agent zewnętrzny przez MCP** — [przykład dla Codex](https://github.com/aievolutionpl/Voice-control-agent#connect-an-agent-over-mcp) pokazuje konfigurację serwera stdio. Poproś agenta o wywołanie `freefall_tasks`, aby sprawdzić połączenie. Narzędzie `freefall_observe` udostępnia obraz ekranu klientowi. W Windows serwer obsługuje symulację.

### Ocena decyzji

| Ustawienie | Działanie |
| --- | --- |
| **Lokalnie** | Domyślne reguły w aplikacji okienkowej. Bez dodatkowych połączeń. |
| **JF · TypeSafe Jev** | Oddzielna usługa. Wpisz klucz w polu **Klucz JF** albo ustaw `TYPESAFE_API_KEY`. W CLI służy do tego `--decider jf`. |
| **Model agenta** | Ocena przez wybrany model. Wymaga poprawnych odpowiedzi JSON i może zwiększyć koszt zadania. |

## Prywatność i ograniczenia

- Poza demem także symulacja wysyła obraz całego wybranego monitora i treść zadania do modelu. Zamknij poufne okna. Zdalna ocena decyzji może dodatkowo wysłać obraz do TypeSafe lub wybranego modelu. Użyj `--decider local` dla lokalnej oceny. Połączenia z dostawcami mogą być płatne.
- Klucz wpisany w oknie działa w pamięci aplikacji. Aplikacja używa standardowych adresów usług lub zmiennych `FREEFALL_*_BASE_URL`. Przed wpisaniem klucza sprawdź, czy ufasz skonfigurowanym adresom. Nie wpisuj sekretów w pole zadania. Dzienniki GUI w `%USERPROFILE%\.freefall\runs` i baza zadań `%USERPROFILE%\.freefall\tasks.sqlite` mogą zawierać treści poleceń, zadań i wpisywany tekst. Dzienniki nie przechowują zrzutów ekranu.
- Model może się pomylić. Reguły i ocena ryzyka nie rozpoznają każdego szkodliwego polecenia. Nadzoruj pracę i zacznij od nieszkodliwego zadania. Windows może blokować sterowanie oknami o wyższych uprawnieniach i na ekranie UAC. Nie zmieniaj układu monitorów w trakcie zadania.
- Windows korzysta z MSS, Win32 SendInput i interfejsu Tk. Funkcje aplikacji Swift takie jak Background, nakładka, skrót push-to-talk, sesja Live z ciągłą rozmową, AX i ukrywanie aplikacji w obrazie są dostępne tylko na Macu. Opcja `--exclude-app` blokuje start na Windows.
- MCP na Windows korzysta z własnej sesji w trybie symulacji. Nie steruje aplikacją okienkową. `serve` nadal przyjmuje połączenia WebSocket klientów macOS, bez kanału sterującego Unix.

## PowerShell

Po rozpakowaniu archiwum wykonaj poniższe polecenia w katalogu z plikiem EXE.

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli doctor --openrouter
.\runtime\python.exe -I -m freefall.cli run --provider fake:demo --text demo
.\runtime\python.exe -I -m freefall.cli run --provider ollama:gemma3 --decider local --text "Otwórz Notatnik"
```

W CLI tryb rzeczywisty wymaga `--live`. Dla OpenRouter podaj `--voice --stt openrouter:elevenlabs/scribe-v2` zamiast `--text` i treści polecenia. W CLI również wstępne fragmenty wypowiedzi mogą trafiać do transkrypcji. Mikrofon obsługuje opcja `--voice`, a nagranie WAV opcja `--voice-file ścieżka.wav`. Zobacz `run --help` oraz [README](https://github.com/aievolutionpl/Voice-control-agent#powershell). CLI zapisuje przebieg w katalogu `runs` w bieżącym folderze.

## Uruchomienie ze źródeł i budowa paczki

W katalogu repozytorium, z Pythonem 3.12 x64 z obsługą Tcl/Tk, wykonaj poniższe polecenia.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[voice,dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m freefall.desktop
```

Do utworzenia ZIP potrzebne są dodatkowo uv 0.13.9 i Zig 0.14.1. Skrypt pobiera przenośny CPython 3.12.16 z python-build-standalone i instaluje przypięte pakiety Windows. Można go też uruchomić na Linuksie z aktywnym środowiskiem Python 3.12.

```powershell
.\.venv\Scripts\python.exe -m pip install uv==0.13.9 ziglang==0.14.1
$env:Path = "$PWD\.venv\Scripts;$env:Path"
.\.venv\Scripts\python.exe scripts\windows\build.py
```

Wynik znajdziesz w `dist\Voice-control-agent-Windows-x64.zip`. Kod Voice-control-agent oraz Freefall jest objęty licencją MIT. Licencje Pythona i zależności pozostają w katalogu runtime.
