# 🚀 Guida al Deployment – Render (Free) + Supabase (Free)

Questa guida spiega come pubblicare gratuitamente il **Calendario Scadenze Condiviso + Bot Telegram** usando **Supabase PostgreSQL** (database persistente gratuito) e **Render** (hosting gratuito dell'app Python).

---

## 📋 Struttura inclusa nello ZIP

```text
calendario-scadenze-render-supabase/
├── server.py              # Server HTTP + API REST
├── db.py                  # Database duale: PostgreSQL (Supabase) in cloud / SQLite in locale
├── telegram_service.py    # Bot Telegram + scheduler notifiche
├── static/
│   ├── index.html         # Frontend
│   ├── app.js             # Logica frontend
│   └── styles.css         # Stile
├── .env.example           # Esempio variabili d'ambiente
├── requirements.txt       # Dipendenze Python (psycopg2-binary per Supabase)
├── Procfile               # Comando di avvio per Render
├── runtime.txt            # Versione Python (3.11.0)
├── render.yaml            # Blueprint Render
├── README.md              # Documentazione generale
├── DEPLOY.md              # Questa guida
└── tests/
    └── test_app.py        # Test automatizzati
```

---

## 1️⃣ Configura il Database su Supabase (Piano Gratuito)

1. Vai su [https://supabase.com](https://supabase.com) e crea un nuovo progetto gratuito (scegli una region europea come **Frankfurt** o **Ireland**).
2. Quando il progetto è pronto, clicca in alto su **Connect** (o vai in **Project Settings → Database**).
3. **IMPORTANTE per Render Free**: seleziona la scheda **Session pooler** (porta `5432`, host tipo `aws-0-eu-central-1.pooler.supabase.com`) e copia la stringa **URI**.
   > Perché *Session pooler*? La connessione diretta `db.<id>.supabase.co` usa IPv6, mentre il piano gratuito di Render supporta solo IPv4. Il **Session pooler** di Supabase funziona perfettamente su IPv4!
4. Sostituisci `[YOUR-PASSWORD]` nella stringa con la password scelta alla creazione del progetto. Esempio:
   ```text
   postgresql://postgres.tuoid:TuaPassword@aws-0-eu-central-1.pooler.supabase.com:5432/postgres
   ```
5. Le tabelle vengono **create automaticamente** da `db.py` al primo avvio del server: non devi eseguire SQL manualmente!

---

## 2️⃣ Pubblica l'App su Render (Piano Gratuito)

1. Estrai lo ZIP e carica i file in un repository **GitHub** (pubblico o privato).
2. Vai su [https://render.com](https://render.com) → **New → Web Service** (oppure **New → Blueprint** usando `render.yaml`) e collega il repository GitHub.
3. Verifica le impostazioni di build e avvio:
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `python server.py`
   - **Plan**: `Free`
4. Nella sezione **Environment Variables** aggiungi:

| Variabile | Valore | Note |
|---|---|---|
| `HOST` | `0.0.0.0` | Obbligatorio per esporre il servizio |
| `DATABASE_URL` | `postgresql://postgres....pooler.supabase.com:5432/postgres` | La URI Session Pooler copiata da Supabase |
| `TELEGRAM_BOT_TOKEN` | *(opzionale)* | Puoi impostarlo anche dall'interfaccia web |
| `TELEGRAM_CHAT_ID` | *(opzionale)* | Puoi rilevarlo dall'interfaccia web |

> **Nota sulla porta:** non impostare `PORT` manualmente se non necessario; Render assegna la porta dinamicamente e `server.py` la legge automaticamente da `PORT`.

5. Clicca **Create Web Service**. Al termine del deploy, apri l'URL `https://<nome-servizio>.onrender.com`.

---

## 3️⃣ Consiglio per il Bot Telegram sul Piano Gratuito di Render

Sul piano gratuito di Render, il servizio entra in **sleep** dopo 15 minuti senza traffico HTTP (e finché dorme lo scheduler in background non gira).

Per fare in modo che gli avvisi Telegram delle **09:00** partano puntuali ogni giorno:
1. Crea un account gratuito su [https://uptimerobot.com](https://uptimerobot.com) o [https://cron-job.org](https://cron-job.org).
2. Imposta un controllo HTTP (GET) ogni **5 o 10 minuti** verso:
   ```text
   https://<nome-servizio>.onrender.com/api/health
   ```
In questo modo il server rimane attivo e i promemoria su Telegram vengono inviati puntualmente.
