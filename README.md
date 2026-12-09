# 📅 Calendario Scadenze Condiviso + Bot Telegram

Applicazione web condivisa per gestire scadenze tra più persone con **calendario mensile**, **vista lista/agenda**, **categorie molti-a-molti**, **colori personalizzabili per ogni scadenza** e **avvisi automatici su un gruppo Telegram** tramite bot.

## Funzionalità principali
- **Condivisione multi-persona**: selettore "Chi sei" nell'intestazione, gestione partecipanti con colori personalizzati e sincronizzazione automatica ogni 5 secondi tra tutti i dispositivi connessi.
- **Calendario, Lista e Vista Categorie**: vista mensile interattiva, agenda raggruppata (Scadute, Oggi, Prossimi 7 giorni, Successive, Completate) e bacheca dedicata alle categorie.
- **Categorie molti-a-molti**: puoi assegnare **più categorie a ogni scadenza** e viceversa associare **più scadenze a una categoria**.
- **Colori personalizzati**: ogni scadenza può avere un proprio colore (palette rapida o selettore personalizzato) visibile nel calendario e nelle card.
- **Bot Telegram per gruppi**:
  - Invio automatico dell'avviso nel gruppo alla data/ora di scadenza.
  - Promemoria anticipato opzionale (15 min, 30 min, 1 ora, 3 ore, 1 giorno, 3 giorni prima).
  - Rilevamento automatico del `Chat ID` del gruppo direttamente dall'interfaccia web.
  - Notifiche facoltative alla creazione o al completamento delle scadenze.
- **Scadenze ricorrenti**: supporto per ripetizione giornaliera, settimanale e mensile.

## Avvio rapido

Non serve installare librerie esterne: usa solo Python 3 standard library + SQLite.

```powershell
python server.py
```

Apri poi il browser su:
- Locale: `http://localhost:8080`
- Rete locale (Wi-Fi/LAN, per altre persone): usa l'indirizzo `http://<IP-LOCALE>:8080` stampato nel terminale all'avvio.

## Configurazione del Bot Telegram

1. Su Telegram apri **@BotFather**, invia `/newbot` e segui le istruzioni per ottenere il **Bot Token**.
2. Aggiungi il bot al tuo **gruppo Telegram** e scrivi un messaggio qualsiasi nel gruppo (es. `ciao`) in modo che Telegram registri l'attività recente.
3. Nel sito clicca **⚙️ Telegram & Team** in alto a destra.
4. Incolla il **Bot Token** e clicca **🔍 Rileva gruppi**: seleziona il tuo gruppo dalla lista per compilare automaticamente il **Chat ID**.
5. Clicca **💾 Salva impostazioni** e poi **📨 Invia messaggio di test** per verificare che il bot scriva nel gruppo.

> Nota: se usi un supergruppo o hai la Privacy Mode attiva su `@BotFather`, scrivere un messaggio nel gruppo o inviare `/start@NomeBot` aiuta Telegram a mostrare il gruppo in `getUpdates`.

## Condivisione fuori dalla rete locale

Se le altre persone non sono sulla stessa rete Wi-Fi, puoi esporre la porta `8080` tramite un tunnel sicuro (ad es. Cloudflare Tunnel `cloudflared tunnel --url http://localhost:8080` o Tailscale) oppure avviare `server.py` su un VPS.

## Test automatizzati

```powershell
python -m unittest discover -s tests -v
```
