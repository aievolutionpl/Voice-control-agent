# Freefall dla Windows

Eksperymentalna wersja [Freefall](https://github.com/walidboulanouar/freefall) dla Windows 10 (od wersji 1607) i Windows 11 x64. Wymaga zwykłej, odblokowanej sesji pulpitu. Nie uruchamiaj jako administrator.

## Pierwsze uruchomienie

1. Rozpakuj cały plik `Freefall-Windows-x64.zip` do własnego katalogu, np. `C:\Freefall`. Zostaw folder `runtime` obok `Freefall.exe`. Paczka zawiera Pythona i biblioteki. Plik EXE jest niepodpisany.
2. Otwórz `Freefall.exe` i wybierz **Uruchom demo**. Demo pobiera obraz jednego monitora i symuluje ustalone działania lokalnie. Nie wymaga sieci ani klucza API.
3. Wybierz dostawcę i wpisz nazwę dostępnego modelu obsługującego obrazy. Dla usługi chmurowej wklej klucz API albo ustaw zmienną środowiskową, np. `OPENAI_API_KEY`. Dla Ollamy podaj nazwę pobranego modelu, np. `gemma3`. W LM Studio uruchom serwer i podaj identyfikator załadowanego modelu.
4. Wybierz ekran, wpisz zadanie, np. „Pokaż, jak otworzyć Notatnik”, i kliknij **Pokaż plan**. Okno zminimalizuje się na czas zadania. Po powrocie przejrzyj plan. Polecenia i dziennik techniczny są po angielsku.
5. Aby wykonać zadanie, zaznacz **Steruj myszą i klawiaturą**, kliknij **Wykonaj** i potwierdź. Po każdym uruchomieniu aplikacja wraca do symulacji. Sterowanie dotyczy aktywnego okna. Numer monitora ogranicza obraz, ale nie ogranicza działania skrótów klawiaturowych.

**Przerwanie zadania** — naciśnij Esc dwukrotnie w ciągu sekundy. Podczas sterowania sam ruch myszy lub klawisz również zatrzymuje zadanie, poza oknem potwierdzania. Jeśli takie okno pozostaje otwarte, wybierz „Nie”. Odmowa lub zmiana aktywnego okna przy potwierdzaniu przerywa zadanie. Uruchomienie sterowania wymaga działającego monitora wejścia.

**Dyktowanie** — przycisk „Dyktuj · OpenAI” wysyła jedną wypowiedź do transkrypcji OpenAI po potwierdzeniu. Mów po pojawieniu się napisu „Słucham…”. Po krótkiej pauzie sprawdź tekst przed uruchomieniem. Przy innym dostawcy modelu potrzebujesz osobnej zmiennej `OPENAI_API_KEY`. W ustawieniach prywatności Windows zezwól aplikacjom klasycznym na dostęp do mikrofonu.

## Prywatność i ograniczenia

- Poza demem także symulacja wysyła obraz całego wybranego monitora i treść zadania do modelu. Zamknij poufne okna. W GUI ocena ryzyka działa lokalnie. CLI może dodatkowo wysyłać obrazy do modelu wskazanego przez `--decider`. Użyj `--decider local` dla lokalnej oceny. Połączenia z dostawcami mogą być płatne.
- Klucz wpisany w oknie działa w pamięci aplikacji. Aplikacja używa standardowych adresów usług lub zmiennych `FREEFALL_*_BASE_URL`. Przed wpisaniem klucza sprawdź, czy ufasz skonfigurowanym adresom. Nie wpisuj sekretów w pole zadania. Dzienniki GUI w `%USERPROFILE%\.freefall\runs` i baza zadań `%USERPROFILE%\.freefall\tasks.sqlite` mogą zawierać treści poleceń, zadań i wpisywany tekst. Dzienniki nie przechowują zrzutów ekranu.
- Model może się pomylić. Reguły i ocena ryzyka nie rozpoznają każdego szkodliwego polecenia. Nadzoruj pracę i zacznij od nieszkodliwego zadania. Windows może blokować sterowanie oknami o wyższych uprawnieniach i na ekranie UAC. Nie zmieniaj układu monitorów w trakcie zadania.
- Windows korzysta z MSS, Win32 SendInput i interfejsu Tk. Funkcje aplikacji Swift takie jak Background, nakładka, skrót push-to-talk, sesja Live z ciągłą rozmową, AX i ukrywanie aplikacji w obrazie są dostępne tylko na Macu. Opcja `--exclude-app` blokuje start na Windows.
- MCP na Windows korzysta z własnej sesji w trybie symulacji. Nie steruje aplikacją okienkową. `serve` nadal przyjmuje połączenia WebSocket klientów macOS, bez kanału sterującego Unix.

## PowerShell

Po rozpakowaniu archiwum uruchom w katalogu z plikiem EXE:

```powershell
.\runtime\python.exe -I -m freefall.cli doctor
.\runtime\python.exe -I -m freefall.cli run --provider fake:demo --text demo
.\runtime\python.exe -I -m freefall.cli run --provider ollama:gemma3 --decider local --text "Otwórz Notatnik"
```

W CLI tryb rzeczywisty wymaga `--live`. Mikrofon obsługuje opcja `--voice`, a nagranie WAV opcja `--voice-file ścieżka.wav`. Zobacz `run --help` oraz [README](https://github.com/walidboulanouar/freefall#command-line). CLI zapisuje przebieg w katalogu `runs` w bieżącym folderze.

## Uruchomienie ze źródeł i budowa paczki

W katalogu repozytorium, z Pythonem 3.12 x64 z obsługą Tcl/Tk, wykonaj:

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

Wynik znajdziesz w `dist\Freefall-Windows-x64.zip`. Kod Freefall jest objęty licencją MIT. Licencje Pythona i zależności pozostają w katalogu runtime.
