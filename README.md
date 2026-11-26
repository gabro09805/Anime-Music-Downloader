# Anime Music Downloader

Cerca nel catalogo di [AnisongDB](https://anisongdb.com/) e scarica le tracce tramite browser o con la GUI desktop.

## Avvio con Docker

Installa e avvia Docker Desktop con i container Linux abilitati. In PowerShell, da questa cartella:

```powershell
docker compose up -d --build
```

Apri **http://localhost:8080** sul server oppure, da un altro dispositivo della rete, usa l'indirizzo IP del server, ad esempio **http://192.168.1.4:8080**. Sostituisci l'indirizzo con quello effettivo del server e consenti, se necessario, la porta TCP nel suo firewall. I download sono salvati nella cartella `downloads` del progetto sul computer che esegue Docker, non nella cartella predefinita del browser. FFmpeg è incluso nell'immagine.

### Indirizzo, porta e cartella

Modifica i valori predefiniti direttamente in `compose.yaml`:

```yaml
ports:
  - "0.0.0.0:8080:8080"
volumes:
  - "./downloads:/downloads"
```

Per esempio, sostituisci il primo `8080` per cambiare la porta del computer e `./downloads` con la cartella desiderata. Lascia invariati il secondo `8080` e `/downloads`, che sono i valori nel container. `0.0.0.0` pubblica la porta su tutte le interfacce IPv4; puoi sostituirlo con l'indirizzo IP locale del server per limitarla a quell'interfaccia, oppure con `127.0.0.1` per consentire solo accessi locali.

In alternativa, senza modificare il file, imposta le variabili `APP_BIND_ADDRESS`, `APP_PORT` e `DOWNLOAD_DIR` in un file `.env` nella stessa cartella di `compose.yaml`:

```dotenv
APP_BIND_ADDRESS=192.168.1.4
APP_PORT=8090
DOWNLOAD_DIR=./musica
```

`APP_BIND_ADDRESS` deve essere un indirizzo presente sul server; omettilo per usare `0.0.0.0`. Per un percorso assoluto su Windows, ad esempio: `DOWNLOAD_DIR=C:\Users\Nome\Music\Anime`. Accertati che il percorso sia accessibile e scrivibile da Docker Desktop. Dopo ogni modifica ricrea il container:

```powershell
docker compose up -d
```

Con l'esempio sopra apri **http://192.168.1.4:8090**; quando la porta è associata solo a quell'interfaccia, `localhost` potrebbe non funzionare. Per fermare il servizio usa `docker compose down`; i file scaricati restano nella cartella scelta.

Il servizio non ha autenticazione: chiunque possa raggiungerlo può usarlo e avviare download sul server. L'app accetta indirizzi IPv4 privati (10.x.x.x, 172.16–31.x.x e 192.168.x.x), localhost e i nomi host indicati in `ALLOWED_HOSTS` (vedi sotto). Il controllo dell'indirizzo non sostituisce un firewall: limita l'accesso alla rete fidata e non esporre la porta su Internet. La pagina deve rimanere aperta durante i download selezionati.

### Accesso da Internet con Nginx Proxy Manager

Per raggiungere l'app tramite un dominio, ad esempio `https://musica.example.com`, indica il nome in `ALLOWED_HOSTS` nel file `.env`; più nomi vanno separati da virgole:

```dotenv
ALLOWED_HOSTS=musica.example.com
```

Ricrea il container con `docker compose up -d`. In Nginx Proxy Manager crea un **Proxy Host** con:

- **Domain Names**: `musica.example.com`
- **Scheme**: `http`; **Forward Hostname / IP**: l'indirizzo IP del server (ad esempio `192.168.1.4`); **Forward Port**: la porta dell'app (`8080`)
- scheda **SSL**: richiedi un certificato Let's Encrypt e attiva **Force SSL**
- **Access List**: crea una lista con utente e password e assegnala al Proxy Host

L'app non ha autenticazione: senza Access List chiunque conosca l'indirizzo può usarla e scaricare file sul server. Il dominio deve puntare all'IP pubblico e il router deve inoltrare le porte 80 e 443 a Nginx Proxy Manager, non la porta dell'app. L'accesso dalla rete locale tramite IP continua a funzionare. Nginx Proxy Manager inoltra per impostazione predefinita l'header `Host`; non sostituirlo con configurazioni personalizzate.

## Utilizzo

1. Cerca per anime, titolo, artista, compositore o in tutti i campi.
2. Seleziona una o più tracce, oppure usa la casella nell'intestazione per selezionarle tutte.
3. Premi **Scarica selezionati**. Al termine compaiono il riepilogo (scaricati, saltati, non riusciti) e la sezione **Cronologia download**.

La colonna **Season** mostra stagione e anno indicati da AnisongDB, mentre **Anno** mostra solo l'anno; se il dato non è disponibile, compare un trattino. Clicca sull'intestazione di una colonna per ordinare i risultati e clicca nuovamente per invertire l'ordine. L'ordinamento di **Season** è alfabetico; per l'ordine cronologico per anno usa **Anno**. I dati mancanti vengono mostrati in fondo.

Nella versione web, **Colonne** permette di scegliere i campi visibili e riordinarli con le frecce; visibilità e ordine sono salvati nel browser. La casella di selezione delle tracce rimane sempre all'inizio. La colonna **Info** apre i dettagli della traccia, mentre **Play Audio** consente l'ascolto. Le colonne per playlist e modifica delle righe presenti sul sito originale non sono incluse. In **Opzioni** si può scegliere se visualizzare il nome anime inglese o giapponese, usando l'altro quando quello scelto manca.

**Ricerca avanzata** permette di combinare anime, titolo, artista e compositore con corrispondenza parziale o esatta e distinzione maiuscole, AND/OR, duplicati e filtri per tipo di sigla, trasmissione, performance, tipo anime, stagione e difficoltà. Inserisci un termine in almeno uno dei campi avanzati; ciascun gruppo di filtri deve avere almeno un valore selezionato. I risultati e le informazioni dipendono dai dati disponibili su AnisongDB.

### Opzioni di output

Il pulsante **Opzioni** consente di scegliere il formato audio **MP3** (predefinito) o **AAC** e di personalizzare il modello del nome con i nomi delle colonne, ad esempio `{Anime} - {Song Name} - {Artist}`. Sono disponibili tutti i campi testuali e numerici elencati nella finestra, inclusi `{Season}`, `{Anno}`, `{Song Type}` e gli ID; le colonne con pulsanti o collegamenti non sono utilizzabili nel nome. `{Anime}` usa la lingua EN o JP scelta nelle opzioni, con ripiego sull'altra lingua se necessario. `{Row Number}` è il numero originario del risultato, non cambia ordinando le righe ed è disponibile nella versione web; nella versione desktop compare `Non disponibile`. I dati mancanti vengono indicati nel nome. I precedenti segnaposto minuscoli restano validi. Non inserire l'estensione nel modello: viene aggiunta automaticamente. I caratteri non validi nei nomi dei file vengono sostituiti.

Se la traccia ha un file audio viene scaricato quello; il video si usa solo quando l'audio manca. I file vengono scaricati dal server europeo di AMQ (`eudist`), molto più veloce dall'Italia; se non risponde o restituisce un errore, vengono provati automaticamente `naedist` e `nawdist`.

Il programma controlla da solo il formato del file di origine: se è già nel formato scelto viene copiato senza conversione, altrimenti (ad esempio per le tracce disponibili solo come video) l'audio viene convertito tramite FFmpeg (incluso nel container), con una possibile ricodifica con perdita di qualità.

Nei file MP3 e AAC vengono scritti i metadati letti dai lettori musicali: titolo, artista, album (il nome dell'anime, nella lingua EN/JP scelta), compositore, anno, genere "Anime" e un commento con tipo di brano, stagione e arrangiatore. Eventuali tag già presenti nel file originale vengono sostituiti.
Le opzioni web sono salvate nel browser e valgono per i successivi download; nella GUI desktop valgono fino alla chiusura dell'applicazione.

### Duplicati e cronologia

I duplicati non vengono scaricati: una traccia viene **saltata** se nella cartella esiste già un file con lo stesso nome oppure se la stessa canzone è già stata scaricata in precedenza e il file è ancora presente. La stessa canzone è riconosciuta tramite l'AMQ Song ID anche quando compare in anime diversi, quindi viene salvata una volta sola. Se cancelli il file, la canzone può essere scaricata di nuovo. I file esistenti non vengono mai sovrascritti.

La sezione **Cronologia download** in fondo alla pagina elenca, dal più recente, ogni tentativo con data, esito (**Scaricato**, **Saltato** o **Non riuscito**), titolo, artista, anime e nome del file o motivo dell'errore. Si può filtrare per esito e svuotare; svuotarla non cancella i file scaricati. Nella versione web la cronologia è salvata sul server nel file `.cronologia-download.json` della cartella dei download (percorso modificabile con la variabile `HISTORY_FILE`), quindi è condivisa da tutti i browser. Nella versione desktop si apre con il pulsante **Cronologia** e viene mostrata anche alla fine di ogni download; è salvata in `.anime-music-downloader/cronologia.json` nella cartella utente. Vengono conservate le ultime 2000 voci.

Le tracce presenti nel database possono essere estratti brevi, non brani completi; alcune potrebbero non avere file disponibili. L'accessibilità dipende dal servizio e dalle sue eventuali limitazioni. Scarica e usa i contenuti soltanto quando disponi dei diritti o delle autorizzazioni necessarie, rispettando le condizioni dei servizi.

## Versione desktop

Rimane disponibile la GUI originale, senza Docker:

```powershell
python anime_music_downloader.py
```

Servono Python 3 con Tkinter e una connessione a Internet. FFmpeg nel `PATH` è necessario per estrarre l'audio dalle tracce disponibili solo come video.
