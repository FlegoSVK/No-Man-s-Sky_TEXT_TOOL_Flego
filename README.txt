================================================================================
  No Man's Sky - TEXT TOOL (Slovenský a český lokalizačný nástroj)
  Súbor:  No Man's Sky_TEXT_TOOL_Flego.exe / nms_text_tool.py
  Autor:  Flego
================================================================================

Samostatný lokalizačný nástroj pre hru No Man's Sky určený na automatickú
extrakciu herných textov, kontrolu a opravu TTF fontov (40/40 SK+CZ znakov),
spätný import prekladu do pôvodných herných archívov a tvorbu hotových
komunitných balíčkov na zdieľanie.

Nástroj pracuje 100 % natívne bez potreby sťahovať či inštalovať externé
utility (HGPAKtool ani MBINCompiler.exe nie sú potrebné).

--------------------------------------------------------------------------------
1. HLAVNÉ FUNKCIE
--------------------------------------------------------------------------------
- Dvojfázový automatický režim:
  * 1. spustenie (ak chýba ORIGINAL.TXT alebo PREKLAD.TXT):
    1. Bezpečne zálohuje originálne súbory z GAMEDATA\PCBANKS\ do
       PREKLAD_DATA\backup_pcbanks\ (záloha sa nikdy neprepíše).
    2. Skontroluje herné fonty v NMSARC.fonts.pak na prítomnosť všetkých
       34 slovenských a 6 českých znakov a vygeneruje vizuálny náhľad
       opravených fontov do PREKLAD_DATA\font_preview_sk.png.
    3. Rozbalí a dekóduje všetkých 9 anglických lokalizačných tabuliek
       (85 146 záznamov) a vytvorí deduplikované súbory ORIGINAL.TXT a
       PREKLAD.TXT (70 573 unikátnych riadkov, UTF-8 bez BOM).

  * 2.+ spustenie (ak existujú ORIGINAL.TXT aj PREKLAD.TXT):
    1. Skontroluje zhodu počtu riadkov a overí zachovanie herných značiek
       (<TAG>, %PREMENNÁ%); prípadné nezrovnalosti zapíše do
       PREKLAD_DATA\qa_warnings.txt.
    2. Rekompiluje všetkých 18 anglických .MBIN súborov naraz (britská
       *_english.mbin aj americká *_usenglish.mbin) priamo v binárnom
       formáte TkLocalisationTable.
    3. Automaticky opraví všetkých 5 chýbajúcich TTF fontov na plnú
       podporu 40/40 SK+CZ znakov a aktualizuje náhľad font_preview_sk.png.
    4. Prebalí archívy NMSARC.MetadataEtc.pak a NMSARC.fonts.pak (HGPAK v2
       so ZSTD kompresiou po 64 KiB blokoch) priamo do GAMEDATA\PCBANKS\.
    5. Aktualizuje veľkosti archívov v BankSignatures.bin (XXTEA šifrovanie),
       takže hra pri štarte nezobrazí varovanie o úprave súborov.
    6. Vytvorí v priečinku DIST\ dva hotové komunitné ZIP balíčky na
       zdieľanie.

- Priamy binárny režim pre .MBIN:
  * Pracuje priamo s natívnymi UTF-8 reťazcami bez XML konverzie — pri
    preklade nehrozí rozbitie XML entít (&amp;, &lt;, &gt;, &#xA;).

- Kontrola a oprava fontov (40/40 SK+CZ):
  * Pokryté znaky: áäčďéíĺľňóôŕšťúýž ÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ ěĚřŘůŮ
  * Hlavné herné fonty (gamefont.ttf, gamefontvr.ttf, gamefont2.ttf,
    gamefont2vr.ttf, boldgamefont.ttf, consolefont.ttf, consolefontvr.ttf,
    editorfont.ttf, editorfontmono.ttf) sú už 40/40 kompletné.
  * Nástroj automaticky opravuje 5 TTF fontov v NMSARC.fonts.pak:
    - fonts/game/consolefont2.ttf                  (+20 znakov -> 40/40)
    - fonts/game/dragon-serial-lightregular.ttf    (+22 znakov -> 40/40)
    - fonts/install/geosanslightnmsv3-regular.ttf  (+23 znakov -> 40/40)
    - fonts/gadugi.ttf                             (+20 znakov -> 40/40)
    - fonts/gadugib.ttf                            (+20 znakov -> 40/40)

- Dva formáty komunitného balíčka v DIST\:
  1. DIST\NoMansSky_SK_Preklad.zip (PCBANKS verzia)
     - Obsahuje upravené NMSARC.MetadataEtc.pak, NMSARC.fonts.pak,
       BankSignatures.bin + 1-klikové skripty INSTALACIA_SK.bat (vytvorí
       hráčovi automatickú zálohu do _ZALOHA_ORIGINAL_SK\),
       ODINSTALACIA_SK.bat a PRECITAJ_MA_SK.txt.
     - Koncoví hráči nepotrebujú Python ani žiadne ďalšie nástroje.
  2. DIST\NoMansSky_SK_Preklad_MOD.zip (MODS verzia)
     - Ľahký archív pre priečinok GAMEDATA\MODS\NoMansSky_SK_Preklad\
       (18× LANGUAGE/*.MBIN + 5× FONTS/*.TTF + PRECITAJ_MA_MOD_SK.txt),
       vhodný pre NexusMods / Vortex.

--------------------------------------------------------------------------------
2. RÝCHLY NÁVOD NA POUŽITIE
--------------------------------------------------------------------------------
1) Skopírujte No Man's Sky_TEXT_TOOL_Flego.exe (prípadne aj skripty
   SPUSTIT_PREKLAD_TOOL.bat a OBNOVIT_ORIGINAL.bat) priamo do hlavného
   priečinka hry No Man's Sky (vedľa priečinkov GAMEDATA\ a Binaries\).

2) 1. spustenie (Extrakcia):
   - Spustite No Man's Sky_TEXT_TOOL_Flego.exe (dvojklikom) alebo
     SPUSTIT_PREKLAD_TOOL.bat.
   - Vytvoria sa súbory ORIGINAL.TXT, PREKLAD.TXT a záloha v
     PREKLAD_DATA\backup_pcbanks\.

3) Preklad textov:
   - Otvorte PREKLAD.TXT v editore podporujúcom UTF-8 (napr. Notepad++,
     VS Code).
   - Ukladajte výhradne v kódovaní UTF-8 (bez BOM).
   - NEMAŽTE a NEPRIDÁVAJTE riadky — počet riadkov v PREKLAD.TXT sa musí
     zhodovať s ORIGINAL.TXT.
   - Viacriadkové texty oddeľujte znakom \n.
   - Neprekladajte a nemeňte herné tagy a premenné ako:
     <TECHNOLOGY>, <STELLAR>, <IMG>, <>, %ITEM%, %AMOUNT%, %NAME%.

4) 2.+ spustenie (Import a tvorba balíčkov):
   - Keď existujú oba súbory ORIGINAL.TXT a PREKLAD.TXT, spustite znova
     No Man's Sky_TEXT_TOOL_Flego.exe (alebo SPUSTIT_PREKLAD_TOOL.bat).
   - Nástroj zostaví preklad do GAMEDATA\PCBANKS\ a uloží hotové balíčky
     do priečinka DIST\.
   - V hre majte nastavený jazyk English (alebo US English).

5) Obnova pôvodných súborov hry:
   - Spustite OBNOVIT_ORIGINAL.bat (alebo z príkazového riadka
     No Man's Sky_TEXT_TOOL_Flego.exe --restore).

--------------------------------------------------------------------------------
3. PARAMETRE PRÍKAZOVÉHO RIADKA (CLI)
--------------------------------------------------------------------------------
Všetky prepínače fungujú rovnako pre .exe aj pre nms_text_tool.py:

  --extract          Vynúti fázu 1 (záloha, kontrola fontov, extrakcia)
  --import           Vynúti fázu 2 (import PREKLAD.TXT, fonty, .pak, ZIP)
  --check-fonts      Skontroluje SK+CZ fonty a vygeneruje font_preview_sk.png
  --restore          Obnoví originálne súbory v GAMEDATA\PCBANKS\ zo zálohy
  --self-test        Spustí nedeštruktívny test formátov (XXTEA, 18/18 MBIN
                     round-trip, HGPAK v2 SHA-256, oprava 5/5 TTF fontov)
  --game-dir CESTA   Cesta k hlavnému priečinku hry No Man's Sky
  --out-dir CESTA    Alternatívny výstupný priečinok (napr. na testovanie bez
                     zásahu do živého priečinka GAMEDATA\PCBANKS\)
  --no-pause         Nepozastaví konzolové okno po dokončení (pre .bat/CI)

Príklad testovania bez zmeny súborov hry:
  "No Man's Sky_TEXT_TOOL_Flego.exe" --self-test --no-pause
  "No Man's Sky_TEXT_TOOL_Flego.exe" --import --out-dir ".\TEST_OUT" --no-pause

--------------------------------------------------------------------------------
4. ZOSTAVENIE .EXE ZO ZDROJOVÉHO KÓDU (PRE GITHUB / VÝVOJÁROV)
--------------------------------------------------------------------------------
Požiadavky:
  - Python 3.14+ (obsahuje vstavanú knižnicu compression.zstd; na staršom
    Pythone nainštalujte balík 'zstandard')
  - Knižnice: pip install fonttools pillow pyinstaller

Príkaz na zostavenie samostatného single-file .exe (PowerShell):

  python -m PyInstaller --noconfirm --clean --onefile --console `
    --name "No Man's Sky_TEXT_TOOL_Flego" `
    --icon ".\goggame-1446213994.ico" `
    --hidden-import=_zstd `
    --hidden-import=compression.zstd `
    --hidden-import=compression._common._streams `
    --exclude-module=tkinter `
    --exclude-module=unittest `
    --exclude-module=pydoc `
    --exclude-module=doctest `
    ".\nms_text_tool.py"

Poznámka: Pri publikovaní na GitHub odporúčame do repozitára nahrať
nms_text_tool.py, SPUSTIT_PREKLAD_TOOL.bat, OBNOVIT_ORIGINAL.bat a tento
README.txt; skompilovaný súbor No Man's Sky_TEXT_TOOL_Flego.exe nahrajte do
sekcie GitHub Releases (a prípadne pridajte PREKLAD_DATA/, DIST/,
ORIGINAL.TXT, PREKLAD.TXT a *.pak do .gitignore).

--------------------------------------------------------------------------------
5. ŠTRUKTÚRA SÚBOROV V PRIEČINKU HRY
--------------------------------------------------------------------------------
  No Man's Sky_TEXT_TOOL_Flego.exe   Samostatný nástroj (nevyžaduje Python)
  nms_text_tool.py                   Zdrojový kód nástroja v Pythone
  SPUSTIT_PREKLAD_TOOL.bat           1-klikový spúšťač (preferuje .exe)
  OBNOVIT_ORIGINAL.bat               1-kliková obnova pôvodnej hry zo zálohy
  README.txt                         Táto dokumentácia
  ORIGINAL.TXT                       Extrahované originálne texty (referencia)
  PREKLAD.TXT                        Súbor určený na preklad
  PREKLAD_DATA\
    backup_pcbanks\                  Záloha pôvodných .pak a BankSignatures.bin
    font_preview_sk.png              Vizuálny náhľad opravených SK+CZ fontov
    extract_report.json              Štatistika extrakcie
    qa_warnings.txt                  Prípadné varovania k zmeneným tagom
  DIST\
    NoMansSky_SK_Preklad.zip         Komunitný balíček (PCBANKS + inštalátor)
    NoMansSky_SK_Preklad_MOD.zip     Komunitný balíček (GAMEDATA\MODS)

--------------------------------------------------------------------------------
6. DÔLEŽITÉ UPOZORNENIA (AKTUALIZÁCIE HRY)
--------------------------------------------------------------------------------
- Aktualizácia hry cez Steam alebo GOG (prípadne Overenie integrity súborov)
  prepíše súbory v GAMEDATA\PCBANKS\ novými verziami.
- Po väčšom patchi hry:
  1. Odstráňte alebo zálohujte starú zložku PREKLAD_DATA\backup_pcbanks\
     (a prípadne starý ORIGINAL.TXT) a nechajte nástroj extrahovať nové
     texty z aktualizovaného NMSARC.MetadataEtc.pak.
  2. Preneste svoje existujúce preklady zo starého PREKLAD.TXT do nového
     (párovanie podľa pôvodného riadku z ORIGINAL.TXT) a znova spustite
     2. fázu importu.

--------------------------------------------------------------------------------
Autor nástroja: Flego
================================================================================
