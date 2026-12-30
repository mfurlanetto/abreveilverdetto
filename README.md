# A breve il verdetto

Bot Telegram goliardico: concettualmente da non prendere sul serio, tecnicamente sì.

Python 3.13, [python-telegram-bot](https://docs.python-telegram-bot.org/) 22 (asyncio), Postgres via asyncpg.
Pensato per girare gratis su **Render** (web service Docker, webhook) con database su **Neon**.

## Comandi

`/start` (o `/menu`) apre il menu a bottoni: saluti, CTS, DPCM, Conte, bimbe, COVID, giurato, torta,
Fibonacci, ghesboro, Pokémon, cocktail, santi, Magic, Lercio, parola (parola a caso dal Wikizionario con
la sua definizione), accadde oggi (eventi in evidenza del giorno su Wikipedia),
🎮 giochi (sottomenu con morra, duello, 💯💯💯 e freccette),
🗺 geografia (sottomenu con nazione, comune con meteo, e montagna: una vetta a caso nel mondo con foto,
altitudine, nazione, catena e descrizione),
trombin (indici di borsa e materie prime: ultimo valore e variazione % sulla chiusura precedente).

Regola: ogni funzione è un pulsante; i comandi slash restano solo dove un pulsante non basta.

| Comando | |
|---|---|
| `/start`, `/menu` | Apre il menu a bottoni |
| `/bravitutti` | Classifiche della chat: vittorie a 💯💯💯, vittorie/sconfitte a morra cinese e duello, top 10 dei "diti più veloci" del duello, vinte/perse e record delle freccette (solo slash, per scelta) |
| (testo con "15" e "18") | Risposta sulla briscola |

### ✊ Morra cinese
Si gioca in gruppo tra due persone (🎮 GIOCHI → ✊ MORRA). La sfida è aperta: accetta il primo che
preme ACCETTO.
Al meglio di 3: vince chi arriva a 2 round vinti, i round pari si ripetono e non contano.
Le mosse restano segrete: chi sceglie lo vede solo nella notifica del bottone, il messaggio
pubblico dice soltanto chi ha già scelto.

Scadenze: la sfida va accettata entro 5 minuti, poi ogni round va giocato entro 60 secondi.
Allo scadere la partita è annullata (non conta in `/bravitutti`) e il bot cancella il proprio
messaggio. Se Telegram non consente la cancellazione, il messaggio
diventa un avviso "⌛". Le scadenze sono salvate nel DB: un timer (`deadlines.py`) si sveglia solo
all'ora della prossima scadenza, senza interrogare il DB a intervalli (Neon resta sospeso quando
non serve), e alla ripartenza del bot gestisce quelle maturate mentre era spento. Le partite in
scadenza sono gestite in parallelo e ognuna per conto suo: un errore su una non ritarda le altre.

Limiti di Telegram (circa 20 messaggi al minuto per gruppo): le chiamate passano da `AIORateLimiter`
di python-telegram-bot, che le accoda invece di farle fallire e ritenta fino a 3 volte dopo un
`RetryAfter`. Le battute finali sono in
`data/morra_battute.json` (segnaposto `{vincitore}` e `{perdente}`).

### 🔫 Duello
Come la morra si gioca in gruppo tra due persone (🎮 GIOCHI → 🔫 DUELLO), al meglio di 3,
e la sfida va accettata entro 5 minuti. In ogni round il bot scrive "pronti…" e, dopo un ritardo
casuale tra 3 e 10 secondi, "🔥 FUOCO!": il primo che preme 🔫 SPARA prende il punto (con il tempo di
reazione), chi spara prima del via regala il punto all'altro. Se nessuno spara entro 10 secondi dal via
il duello è annullato e il messaggio cancellato. Il "FUOCO!" lo dà il timer delle scadenze: un colpo vale
solo dopo che il via è stato registrato, e il bottone porta il numero del round, così un click tardivo
non conta come falsa partenza nel round successivo. Il "FUOCO!" vale solo dopo essere stato mostrato:
se il messaggio non si può modificare il round non parte e il timer riprova dopo 2 secondi. Conta l'ordine di arrivo dei click al server, quindi
anche la rete di ognuno. Battute finali in `data/duello_battute.json`.
Ogni colpo valido aggiorna il record personale di reazione (anche se il duello poi viene annullato):
`/bravitutti` mostra la top 10 "DITI PIÙ VELOCI" della chat. Le falsi partenze non hanno un tempo.

### 🎯 Freccette
In gruppo tra due persone (🎮 GIOCHI → 🎯 FRECCETTE): 3 turni da 3 freccette a testa, a turni alterni,
vince il totale più alto; in caso di parità spareggio a una freccetta a testa finché uno supera l'altro.
Il lancio è il 🎯 animato di Telegram ([`sendDice`](https://core.telegram.org/bots/api#senddice), valore
1-6 estratto da Telegram): lo invia il bot quando chi è di turno preme 🎯 LANCIA, quindi non si può
truccare né inoltrare. Punti: 6 (centro) 50, 5 → 25, 4 → 15, 3 → 10, 2 → 5, 1 (fuori) 0; il
significato dei valori non è documentato da Telegram. Il punteggio compare dopo l'animazione (stima
di 3,5 secondi) e a fine turno i 🎯 vengono cancellati uno per uno con `deleteMessage` (non
`deleteMessages`, che salta in silenzio i messaggi non cancellabili); nel log compare
`🎯 della partita N: cancellati X su Y (id …)` e, per ogni errore, il motivo dato da Telegram. Sfida da accettare entro
5 minuti, 60 secondi per lanciare: altrimenti la partita è annullata (non conta in classifica) e i
messaggi cancellati. `/bravitutti` mostra vinte, perse e record di punti in una partita (solo i 9
lanci regolari). Battute finali in `data/freccette_battute.json`.

### 💯💯💯
Ogni tiro vale un multiplo di 5 tra 5 e 100. Dopo il primo tiro si può tentare un secondo giro:
vince chi fa **esattamente 100**. Un tentativo al minuto per utente; record giornaliero per chat
(valore più alto ≤ 100, a parità vince chi ha usato meno giri, a parità assoluta resta il primo).
Solo chi ha avviato la partita può premere "Yes/No". Alcune somme hanno una GIF dedicata (es. 130 e 180).

## Architettura

```
abreveilverdetto/
  __main__.py   avvio: webhook se c'è un URL pubblico (WEBHOOK_BASE_URL/RENDER_EXTERNAL_URL), altrimenti polling
  app.py        costruzione dell'Application e registrazione degli handler (con log di ogni update)
  web.py        server HTTP: webhook su /telegram, controllo di salute su / e /health
  commands/     comandi divisi per tipo; __init__.py contiene il registro COMMANDS e il menu
    quotes.py       frasi a caso e CTS
    images.py       immagini locali e Magic
    external.py     COVID, comune, nazione, Pokémon, cocktail
    centocento.py   💯💯💯 e /bravitutti
    morra.py        morra cinese: sfida, mosse segrete, risultato
    duello.py       duello: sfida, "FUOCO!" dal timer, colpi
    freccette.py    freccette: sfida, lanci con sendDice, pulizia dei 🎯
    giochi.py       scadenze comuni dei giochi per il timer
    fibonacci.py    Fibonacci (menu con richiesta del numero massimo)
    chat.py         messaggi liberi (15 e 18, risposte a Fibonacci)
    dizionario.py   parola a caso dal Wikizionario
    accadde.py      eventi in evidenza del giorno da Wikipedia
    montagna.py     montagna a caso: foto, dati e attribuzioni
    trombin.py      indici di borsa e materie prime
  registry.py   dichiarazione e validazione dei comandi (con sottomenu)
  telegram_io.py dipendenze condivise e invio di media con cache dei file_id
  errors.py     gestione degli errori
  game.py       regole pure di 💯💯💯 e Fibonacci
  morra.py      regole pure della morra cinese (al meglio di 3, scadenze)
  duel.py       regole pure del duello (al meglio di 3, falsa partenza, scadenze)
  darts.py      regole pure delle freccette (turni, punteggi, spareggio, scadenze)
  deadlines.py  timer che si sveglia alla prossima scadenza (morra, duello e freccette)
  wiktionary.py estrazione delle definizioni italiane dal wikitext del Wikizionario
  onthisday.py  feed "accadde oggi" di Wikipedia: lettura e nome/URL della pagina del giorno
  mountains.py  montagne: dati da data/mountains.json, descrizione e foto (con licenza) da Wikipedia
  markets.py    strumenti di TROMBIN e lettura delle quotazioni di Yahoo Finance
  services.py   API esterne con timeout e cache (comuni, COVID, Pokédex, meteo, cocktail, Wikizionario, Wikipedia, Yahoo Finance)
  storage.py    Postgres (produzione) / memoria (sviluppo), stessa interfaccia e stessi test
  schema.sql    schema del DB, applicato in modo idempotente a ogni avvio
  content.py    frasi (data/*.json) e immagini (media/), validate all'avvio
  text.py       formattazione HTML ed escape
data/           frasi e dataset statici
media/          immagini
scripts/        rigenerazione del dataset dei paesi e delle bandiere
tests/          pytest: logica, storage su Postgres reale, handler contro una Bot API finta
```

Scelte principali:

- **Nessuno stato in memoria.** I bottoni portano nel `callback_data` ciò che serve; partite,
  cooldown, record e vittorie stanno nel DB. Riavvii e scale-to-zero non fanno perdere nulla.
- **Operazioni atomiche** su Postgres (`INSERT … ON CONFLICT … WHERE`, `UPDATE … RETURNING`):
  doppio click e click simultanei non producono doppie vittorie o partite chiuse due volte.
- **Timeout e cache** su tutte le chiamate esterne; se un refresh fallisce si usa l'ultima copia valida.
- **Immagini caricate una volta sola**: il `file_id` restituito da Telegram viene salvato e riusato.
- **Solo HTML con escape** in tutti i messaggi (niente più errori di MarkdownV2 su nomi con `-`, `_`, `'`).
- **Nessun segreto nel repository.** Il webhook è protetto da `secret_token` (header
  `X-Telegram-Bot-Api-Secret-Token`); i log non contengono il token né la API key del meteo.

## Aggiungere un comando

Scrivi la funzione nel modulo di `abreveilverdetto/commands/` del tipo giusto (o in uno nuovo)
e aggiungila al registro `COMMANDS` in `abreveilverdetto/commands/__init__.py`:

```python
MenuCommand("chiave", "🎲 etichetta", funzione, row=2)
```

- `funzione(query, context)` riceve il click sul bottone del menu.
- `row` è la riga del menu; l'ordine nella lista è l'ordine dei bottoni nella riga.
- Se il comando ha bottoni propri, dichiara un `Callback("prefisso", "regex", handler)` in
  `callbacks=(...)` e genera il `callback_data` con `Callback.data(...)`.
- I comandi slash vanno in `slash=(SlashCommand(("nome",), handler, "descrizione"),)`:
  all'avvio il bot pubblica l'elenco su Telegram per l'autocompletamento.

Chiavi o prefissi duplicati, righe non consecutive, nomi non validi e `callback_data` oltre
i 64 byte fanno fallire l'avvio (e i test) con l'elenco degli errori.

## Configurazione

Variabili d'ambiente (vedi `.env.example`):

| Variabile | Obbligatoria | Descrizione |
|---|---|---|
| `TELEGRAM_TOKEN` | sì | Token di @BotFather |
| `DATABASE_URL` | in produzione | Connection string Postgres (Neon). Senza: storage in memoria |
| `WEBHOOK_BASE_URL` | no | URL pubblico del servizio. Su Render si usa `RENDER_EXTERNAL_URL`. Senza nessuno dei due: long polling |
| `WEBHOOK_SECRET` | no | Default: derivato dal token (stabile tra i riavvii) |
| `OPENWEATHERMAP_API_KEY` | no | Senza chiave `/comune` non mostra il meteo |
| `PORT` | no | Default 8000 (Render la imposta da sé, 10000) |
| `BOT_TIMEZONE` | no | Default `Europe/Rome` |

## Messa in produzione (gratuita)

### 0. Revoca le credenziali vecchie
Token del bot e chiave OpenWeatherMap erano committati nella history pubblica del repository.
1. @BotFather → `/mybots` → il bot → *API Token* → *Revoke current token*. Usa il nuovo token.
2. OpenWeatherMap → *API keys*: elimina la chiave vecchia e generane una nuova.

### 1. Database su Neon
1. Crea un account su <https://neon.com> e un progetto (regione europea, es. Frankfurt).
2. Copia la connection string (`postgresql://…?sslmode=require…`). Va bene sia quella diretta
   sia quella *pooled*: il bot gestisce entrambe e rimuove `channel_binding`, che asyncpg non supporta.
3. Le tabelle vengono create dal bot al primo avvio.

Piano gratuito Neon (documentazione ufficiale, ottobre 2026): 1 GB per progetto, 100 CU-ore al mese;
il database si sospende quando è inattivo e si riattiva da solo alla prima connessione.

### 2. Web service su Render
Due modi equivalenti:

- **Blueprint**: Dashboard → *New* → *Blueprint* → repository `mfurlanetto/abreveilverdetto`.
  Render legge `render.yaml` (web service Docker, piano Free, Frankfurt) e chiede i valori di
  `TELEGRAM_TOKEN`, `DATABASE_URL` e `OPENWEATHERMAP_API_KEY`.
- **Manuale**: *New* → *Web Service* → repository → *Language* **Docker**, *Instance Type* **Free**,
  regione Frankfurt; in *Environment* aggiungi le stesse tre variabili.

Non servono altre impostazioni: Render imposta `PORT` e `RENDER_EXTERNAL_URL`, e all'avvio il bot
registra da solo il webhook su `https://<servizio>.onrender.com/telegram`. Come *Health Check Path*
si può indicare `/health` (risponde 200 "ok" senza toccare il database).

Piano Free ([documentazione Render](https://render.com/docs/free)): 750 ore-istanza al mese per workspace,
consumate solo mentre il servizio è acceso; si spegne dopo 15 minuti senza traffico e si riaccende
in circa un minuto alla prima richiesta. Telegram ritenta la consegna, quindi il primo messaggio dopo
una pausa arriva in ritardo ma non va perso (il bot non scarta mai gli update in coda). Non usare il
Postgres gratuito di Render: scade dopo 30 giorni.

Durante il risveglio Render può rispondere a Telegram `429 Too Many Requests` (visibile con
`getWebhookInfo` in `last_error_message`): Telegram ritenta più tardi, con tempi non documentati, e
il primo /start sembra ignorato. Rimedio: un servizio di ping esterno (es. cron-job.org) che chiami
`https://<servizio>.onrender.com/health` ogni 10 minuti, così il servizio non si spegne; acceso tutto
il mese consuma circa 744 delle 750 ore gratuite. Nei log ogni update compare come
`Update <id>: comando /start, chat <id>, ritardo <s> s`: il ritardo mostra le consegne ritentate.

Il codice non dipende da Render: funziona su qualsiasi host che esegua un container ed esponga una porta HTTP
(in quel caso imposta `WEBHOOK_BASE_URL`).

### 3. Gruppi
Per far funzionare la risposta a "15 e 18" nei gruppi il bot deve leggere tutti i messaggi:
@BotFather → `/setprivacy` → *Disable* (poi rimuovi e riaggiungi il bot al gruppo).

## Sviluppo locale

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # inserisci almeno TELEGRAM_TOKEN (meglio un bot di test)
set -a; . ./.env; set +a
python -m abreveilverdetto          # senza WEBHOOK_BASE_URL usa il polling
```

Test e lint:

```bash
ruff format --check . && ruff check .
pytest -q                                            # i test Postgres vengono saltati
TEST_DATABASE_URL=postgresql://… pytest -q           # anche contro un Postgres reale
```

## Fonti dati

| Comando | Fonte | Note |
|---|---|---|
| comune | [matteocontrini/comuni-json](https://github.com/matteocontrini/comuni-json) | cache 24 h |
| comune (colore zona) | `data/regions_ita.json` | dati statici storici, inverno 2020-21 |
| comune (meteo) | [OpenWeatherMap Current Weather](https://openweathermap.org/current) | facoltativo |
| covid | [pcm-dpc/COVID-19](https://github.com/pcm-dpc/COVID-19) | ultimo dato: 8 gennaio 2025; il bot mostra un avviso |
| pokemon | [HybridShivam/Pokemon](https://github.com/HybridShivam/Pokemon) (nomi/tipi), [PokeAPI/sprites](https://github.com/PokeAPI/sprites) (immagini) | cache 24 h |
| nazione | [mledoze/countries](https://github.com/mledoze/countries), IANA tz database (offset UTC calcolati al momento, ora legale inclusa, via `zoneinfo` + `tzdata`), [samayo/country-json](https://github.com/samayo/country-json) (popolazione, **non ufficiale**, ~2018) | snapshot statico in `data/countries.json`, rigenerabile con `scripts/build_countries.py` |
| cocktail | [TheCocktailDB](https://www.thecocktaildb.com/api.php) | chiave pubblica di test `1` |
| parola | [Wikizionario](https://it.wiktionary.org) (API MediaWiki) | in tempo reale; contenuti **CC BY-SA 4.0**: ogni risposta cita la voce e la licenza |
| accadde oggi | [Wikipedia](https://it.wikipedia.org) (REST API, feed `onthisday/selected`) | eventi in evidenza del giorno (in italiano nascite e morti sono vuote); cache 6 h per data; **CC BY-SA 4.0**: ogni risposta cita la pagina del giorno e la licenza |
| montagna | [Wikidata](https://www.wikidata.org) (altitudine, nazioni, catena, foto; **CC0**), [Wikipedia](https://it.wikipedia.org) (introduzione della voce, **CC BY-SA 4.0**), [Wikimedia Commons](https://commons.wikimedia.org) (foto, licenza per file) | snapshot di ~4500 vette con voce italiana e foto in `data/mountains.json`, rigenerabile con `scripts/build_mountains.py`; a runtime una richiesta a it.wikipedia per testo e metadati della foto, cache 24 h per vetta; ogni didascalia cita voce, licenza del testo, autore e licenza della foto; se Wikipedia non risponde restano i dati di Wikidata |
| trombin | Yahoo Finance (endpoint `v7/finance/spark`, **non ufficiale**) | una richiesta per tutti i 13 strumenti, cache 60 s; dati per uso personale, possibili ritardi |

### Wikizionario
- Ogni click fa una richiesta all'API con 20 pagine casuali; il bot sceglie una di quelle con una
  sezione italiana e almeno una definizione (circa metà delle pagine è in altre lingue).
- Wikimedia richiede uno User-Agent con un contatto, che il bot invia
  ([linee guida](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_API_Usage_Guidelines)),
  e applica un limite per indirizzo IP ai client non autenticati
  ([limiti](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits)). Se risponde 429 il bot
  avvisa di riprovare dopo un minuto. Su un host con IP di uscita condivisi il limite può
  scattare anche per traffico di altri.
- `tests/data/onthisday_selected_11_13.json` contiene gli eventi in evidenza reali del 13 novembre
  (Wikipedia, CC BY-SA 4.0), ridotti ai campi usati.
- `tests/data/wiktionary_samples.json` contiene voci reali del Wikizionario (CC BY-SA 4.0,
  autori: contributori del Wikizionario) usate per testare il parser.

### Yahoo Finance
- Yahoo non ha un'API pubblica documentata: l'endpoint usato può cambiare o essere bloccato senza
  preavviso, e i dati sono per uso personale e non commerciale.
- Una sola richiesta restituisce indici e materie prime: 13 richieste singole in sequenza
  ricevevano già HTTP 429 (verificato il 9/11/2026). Senza User-Agent Yahoo risponde sempre 429.
- I valori di un mercato fuori dalla sessione regolare sono segnati con `*` (ultima chiusura).
- `tests/data/yahoo_spark_sample.json` è una risposta reale salvata per i test.
