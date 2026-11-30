# Anime Music Downloader

Cerca nel catalogo di [AnisongDB](https://anisongdb.com/) e scarica le tracce tramite browser o con la GUI desktop. Sia nella versione web sia nella GUI desktop puoi anche partire dagli elenchi di [anison.online](https://anison.online/en/) (stagioni, classifiche, anime, artisti) e scaricare le tracce corrispondenti da AnisongDB.

## Avvio con Docker

Installa e avvia Docker Desktop con i container Linux abilitati. In PowerShell, da questa cartella:

```powershell
docker compose up -d --build
```

Apri **http://localhost:8080** sul server oppure, da un altro dispositivo della rete, usa l'indirizzo IP del server, ad esempio **http://192.168.1.4:8080**. Sostituisci l'indirizzo con quello effettivo del server e consenti, se necessario, la porta TCP nel suo firewall. I download sono salvati nella cartella `downloads` del progetto sul computer che esegue Docker, non nella cartella predefinita del browser. Opzioni, colonne e scelte della scheda anison.online sono salvate nella cartella `config` del progetto, quindi restano ricreando il container e valgono da ogni browser e computer. FFmpeg è incluso nell'immagine.

### Indirizzo, porta e cartella

Modifica i valori predefiniti direttamente in `compose.yaml`:

```yaml
ports:
  - "0.0.0.0:8080:8080"
volumes:
  - "./downloads:/downloads"
```

Per esempio, sostituisci il primo `8080` per cambiare la porta del computer e `./downloads` con la cartella desiderata. Lascia invariati il secondo `8080` e `/downloads`, che sono i valori nel container. `0.0.0.0` pubblica la porta su tutte le interfacce IPv4; puoi sostituirlo con l'indirizzo IP locale del server per limitarla a quell'interfaccia, oppure con `127.0.0.1` per consentire solo accessi locali.

In alternativa, senza modificare il file, imposta le variabili `APP_BIND_ADDRESS`, `APP_PORT`, `DOWNLOAD_DIR` e `CONFIG_DIR` (cartella delle impostazioni, predefinita `./config`) in un file `.env` nella stessa cartella di `compose.yaml`. Il file [`.env.example`](.env.example) elenca tutte le variabili disponibili: copialo in `.env` (`Copy-Item .env.example .env`) e modificalo. Per esempio:

```dotenv
APP_BIND_ADDRESS=192.168.1.4
APP_PORT=8090
DOWNLOAD_DIR=./musica
```

`APP_BIND_ADDRESS` deve essere un indirizzo presente sul server; omettilo per usare `0.0.0.0`. Per un percorso assoluto su Windows, ad esempio: `DOWNLOAD_DIR=C:\Users\Nome\Music\Anime`. Accertati che il percorso sia accessibile e scrivibile da Docker Desktop. Dopo ogni modifica ricrea il container:

```powershell
docker compose up -d
```

### Utente del container

Il container gira con l'utente e il gruppo 1000:1000; per usarne altri imposta `PUID` e `PGID` nel file `.env`, ad esempio `PUID=1001` e `PGID=1001`. Su Linux o su un NAS l'utente deve poter scrivere nelle cartelle dei download e delle impostazioni: creale prima del primo avvio (altrimenti Docker le crea come root) oppure, se esistono già o il container girava come root, assegnale all'utente:

```bash
mkdir -p downloads config
sudo chown -R 1000:1000 downloads config
```

Con Docker Desktop su Windows questo passaggio non serve.

In alternativa puoi usare un volume Docker al posto di una cartella: imposta ad esempio `CONFIG_DIR=anime-config` (o `DOWNLOAD_DIR=anime-musica`) nel file `.env` e dichiara il volume nella sezione `volumes:` in fondo a `compose.yaml`, già presente come commento. Docker crea il volume al primo avvio, già assegnato all'utente scelto, senza bisogno di `chown`. Dopo aver cambiato `PUID` o `PGID` ricrea l'immagine con `docker compose up -d --build`; un volume già creato mantiene il proprietario precedente.

Con l'esempio sopra apri **http://192.168.1.4:8090**; quando la porta è associata solo a quell'interfaccia, `localhost` potrebbe non funzionare. Per fermare il servizio usa `docker compose down`; i file scaricati restano nella cartella scelta.

Senza utente e password (vedi sotto) chiunque possa raggiungere il servizio può usarlo e avviare download sul server. L'app accetta indirizzi IPv4 privati (10.x.x.x, 172.16–31.x.x e 192.168.x.x), localhost e i nomi host indicati in `ALLOWED_HOSTS` (vedi sotto). Il controllo dell'indirizzo non sostituisce un firewall: limita l'accesso alla rete fidata e non esporre la porta su Internet. La pagina deve rimanere aperta durante i download selezionati.

### Accesso con utente e password

Per chiedere un login prima di aprire la pagina, imposta utente e password nel file `.env` (oppure direttamente nella sezione `environment` di `compose.yaml`) e ricrea il container con `docker compose up -d`:

```dotenv
APP_USERNAME=mario
APP_PASSWORD=una-password-lunga
```

Il login vale solo per la versione web in Docker; l'app desktop non lo usa. Lasciando vuote entrambe le variabili l'accesso resta libero; impostarne solo una impedisce l'avvio del container. Con **Ricorda l'accesso** il browser resta collegato per 30 giorni, altrimenti fino alla chiusura del browser (al massimo 24 ore). Il pulsante **Esci** in alto a destra chiude la sessione. Cambiando utente o password tutti i dispositivi devono accedere di nuovo. La chiave che firma gli accessi è salvata in `config/.chiave-sessione`: eliminala e riavvia il container per disconnettere tutti. Su HTTP la password viaggia in chiaro: da Internet usa sempre HTTPS (ad esempio con Nginx Proxy Manager, sotto).

### Accesso da Internet con Nginx Proxy Manager

Per raggiungere l'app tramite un dominio, ad esempio `https://musica.example.com`, indica il nome in `ALLOWED_HOSTS` nel file `.env`; più nomi vanno separati da virgole:

```dotenv
ALLOWED_HOSTS=musica.example.com
```

Ricrea il container con `docker compose up -d`. In Nginx Proxy Manager crea un **Proxy Host** con:

- **Domain Names**: `musica.example.com`
- **Scheme**: `http`; **Forward Hostname / IP**: l'indirizzo IP del server (ad esempio `192.168.1.4`); **Forward Port**: la porta dell'app (`8080`)
- scheda **SSL**: richiedi un certificato Let's Encrypt e attiva **Force SSL**
- **Access List** (facoltativa se hai impostato `APP_USERNAME` e `APP_PASSWORD`): una lista con utente e password aggiunge un secondo livello di protezione

Senza login dell'app né Access List chiunque conosca l'indirizzo può usarla e scaricare file sul server. Il dominio deve puntare all'IP pubblico e il router deve inoltrare le porte 80 e 443 a Nginx Proxy Manager, non la porta dell'app. L'accesso dalla rete locale tramite IP continua a funzionare. Nginx Proxy Manager inoltra per impostazione predefinita l'header `Host`; non sostituirlo con configurazioni personalizzate.

## Utilizzo

1. Cerca per anime, titolo, artista, compositore o in tutti i campi.
2. Seleziona una o più tracce, oppure usa la casella nell'intestazione per selezionarle tutte.
3. Premi **Scarica selezionati**. I brani vengono scaricati uno alla volta: con **Ferma download** la coda si interrompe dopo il brano in corso e quelli non ancora scaricati restano selezionati. Al termine compare il riepilogo (scaricati, saltati, non riusciti); i dettagli sono nella **Cronologia**, che si apre con il pulsante accanto a **Opzioni**.

La colonna **Season** mostra stagione e anno indicati da AnisongDB, mentre **Anno** mostra solo l'anno; se il dato non è disponibile, compare un trattino. Clicca sull'intestazione di una colonna per ordinare i risultati e clicca nuovamente per invertire l'ordine. L'ordinamento di **Season** è alfabetico; per l'ordine cronologico per anno usa **Anno**. I dati mancanti vengono mostrati in fondo.

Nella versione web, **Colonne** permette di scegliere i campi visibili e riordinarli con le frecce; visibilità e ordine sono salvati sul server. La casella di selezione delle tracce rimane sempre all'inizio. La colonna **Info** apre i dettagli della traccia, mentre **Play Audio** consente l'ascolto. Le colonne per playlist e modifica delle righe presenti sul sito originale non sono incluse. In **Opzioni** si può scegliere se visualizzare il nome anime inglese o giapponese, usando l'altro quando quello scelto manca.

**Ricerca avanzata** permette di combinare anime, titolo, artista e compositore con corrispondenza parziale o esatta e distinzione maiuscole, AND/OR, duplicati e filtri per tipo di sigla, trasmissione, performance, tipo anime, stagione e difficoltà. Inserisci un termine in almeno uno dei campi avanzati; ciascun gruppo di filtri deve avere almeno un valore selezionato. I risultati e le informazioni dipendono dai dati disponibili su AnisongDB.

### Scheda anison.online

La barra in alto della versione web passa dalla scheda **AnisongDB** (la ricerca descritta sopra) alla scheda **anison.online**, che usa gli elenchi del sito anison.online per trovare i brani. La scheda scelta viene ricordata dal browser. Come **Fonte** puoi scegliere:

- **Classifica brani** (predefinita): la classifica per visualizzazioni YouTube di un anno (*Classifiche annuali*) o di una stagione, eventualmente filtrata per **Categoria artista** (cantanti donne, gruppi, personaggi anime...). I brani compaiono nell'ordine della classifica e il numero nella colonna **#** è la posizione, usabile nel nome del file con `{Row Number}`;
- **Stagione (lista anime)**: tutti i brani degli anime di una stagione (anche *Tutte le stagioni* e *Film*);
- **Cerca brano** o **Cerca anime**: la ricerca di anison.online per titolo del brano o dell'anime;
- **Novità (pagina principale)**: i brani in evidenza nella home del sito;
- **Link di anison.online**: incolla l'indirizzo di una pagina del sito (home, ricerca, stagione, classifica, anime o artista).

Per scaricare la parte alta di una classifica indica il numero in **Primi** e premi **Seleziona**: vengono selezionati i primi brani dell'elenco. Clicca sul nome di un anime per elencare tutti i suoi brani (la ricerca anime ne mostra solo alcuni), sulla freccia ↗ per aprire il brano su anison.online e su **Carica altri risultati** quando la ricerca ha più pagine.

anison.online non ospita file audio: per ogni brano selezionato **Trova su AnisongDB** cerca la traccia più simile per titolo, artista, anime e tipo di sigla, con tolleranza per le diverse traslitterazioni (ad esempio *Yusha*/*Yuusha*). Se la somiglianza è alta la traccia viene scelta automaticamente (**Trovata**); altrimenti compare **Da verificare** e puoi scegliere la traccia giusta dall'elenco dei candidati, controllarla con **Info** e ascoltarla con ▶, oppure lasciare **Nessuna**. Rilanciando **Trova su AnisongDB** vengono cercati solo i brani senza una traccia scelta (**Da verificare**, **Nessuna corrispondenza**, ricerche non riuscite o non ancora fatte); quelli già trovati o esclusi restano come sono e si possono cambiare dal menu o con **Cerca**. **Scarica selezionati** esegue prima la ricerca per i brani non ancora abbinati e poi scarica da AnisongDB solo quelli con una traccia scelta, con le stesse opzioni di output, controllo dei duplicati e cronologia della scheda AnisongDB. I brani da verificare restano selezionati: scegli la traccia e premi di nuovo il pulsante. Durante la ricerca e i download il pulsante **Ferma ricerca**/**Ferma download** interrompe l'operazione dopo il brano in corso.

Se la traccia giusta non è tra i candidati, o il brano non è stato trovato, premi **Cerca** nella riga: si apre una ricerca manuale su AnisongDB con titolo e anime già compilati. Usa una o più voci tra **Titolo**, **Anime** e **Artista** (basta una parte del nome; svuota quelle che non servono) e scegli se devono corrispondere tutte o ne basta una. I risultati più simili al brano compaiono per primi; ascoltali con ▶ e premi **Usa** su quello giusto. Durante le partite classificate di AMQ, AnisongDB consente solo la ricerca per anime.

In quei momenti **Trova su AnisongDB** cerca il brano tra le tracce dell'anime; se non lo trova, la riga mostra in azzurro **Ricerca disattivata** (passa il mouse per i dettagli) invece di un errore: riprova più tardi o usa **Cerca** con il nome dell'anime. Gli altri problemi compaiono come **Ricerca non riuscita**, con il motivo anche sotto la tabella.

Le scelte fatte a mano, dal menu dei candidati o con **Cerca**, comprese le esclusioni (**Nessuna**), valgono per la lista aperta: restano se rilanci **Trova su AnisongDB** su uno o più brani e con **Carica altri risultati**, e si azzerano quando carichi una nuova lista (ad esempio un'altra classifica, una stagione, una ricerca o i brani di un anime) o ricarichi la pagina. I risultati della ricerca automatica restano invece in memoria finché la pagina è aperta.

Le pagine di anison.online vengono lette dal server con al massimo una richiesta al secondo, come chiede il sito. Se il sito cambia la struttura delle pagine, alcuni elenchi potrebbero non essere letti correttamente.

### Scheda Libreria

La scheda **Libreria** elenca i brani MP3 e AAC presenti nella cartella dei download (non nelle sottocartelle), con la miniatura della copertina e i metadati scritti nel file: titolo, artista, anime (album), anno, commento, compositore e genere. Cliccando la miniatura la copertina si apre a dimensione intera. L'elenco viene letto all'apertura della scheda; dopo nuovi download usa **Aggiorna**. Con **Filtra** cerchi per titolo, artista, anime o nome del file, e con **Mostra** puoi vedere solo i brani **senza copertina** (o solo quelli con la copertina). Con **Colonne** scegli quali colonne mostrare e le riordini con le frecce, come nella scheda AnisongDB; la colonna **Azione** (**Esito** nella GUI desktop) resta sempre visibile e in fondo. La scelta viene salvata come le colonne della scheda AnisongDB.

Ai brani senza copertina puoi aggiungerla con **Aggiungi copertina** nella riga oppure, per tutti i brani senza copertina mostrati, con **Aggiungi copertine mancanti** (interrompibile con **Ferma copertine**, che si ferma dopo il brano in corso). Il brano viene prima riconosciuto su AnisongDB: dalla cronologia dei download, se il file è stato scaricato con il programma, altrimenti cercando titolo, artista, anime e tipo di brano letti dai metadati (o, se mancano, dal nome del file nel formato `Artista - Titolo`). La copertina viene poi presa da AniList o Kitsu come durante il download e aggiunta al file, senza toccare l'audio e gli altri metadati. L'esito compare nella riga (**Copertina aggiunta**, **Traccia non trovata** se il brano non è stato riconosciuto con sicurezza, **Copertina non trovata** se i siti non hanno l'immagine o non rispondono): passa il mouse sull'esito per vedere la traccia riconosciuta.

Se il brano non viene riconosciuto, o la copertina è sbagliata perché è stata riconosciuta la traccia sbagliata, usa **Cerca traccia** nella riga: si apre la stessa ricerca manuale su AnisongDB della scheda anison.online, con titolo e anime letti dai metadati. Premendo **Usa** sulla traccia giusta la copertina del suo anime viene scritta nel file, al posto di quella presente. Si possono scegliere solo le tracce con i collegamenti ai siti dell'anime (AniList, MyAnimeList, Kitsu), da cui arriva la copertina.

Per correggere a mano titolo, artista, anime (album), anno, commento, compositore o genere premi prima **Abilita modifica metadati**: compare il pulsante **Modifica** su ogni brano, che apre i campi da cambiare. Un campo lasciato vuoto viene tolto dal file; copertina, audio e gli altri metadati restano come sono. La modifica va abilitata ogni volta (non viene ricordata) e si disattiva con lo stesso pulsante.

### Opzioni di output

Il pulsante **Opzioni** consente di scegliere il formato audio **MP3** (predefinito) o **AAC** e di personalizzare il modello del nome con i nomi delle colonne, ad esempio `{Anime} - {Song Name} - {Artist}`. Sono disponibili tutti i campi testuali e numerici elencati nella finestra, inclusi `{Season}`, `{Anno}`, `{Song Type}` e gli ID; le colonne con pulsanti o collegamenti non sono utilizzabili nel nome. `{Anime}` usa la lingua EN o JP scelta nelle opzioni, con ripiego sull'altra lingua se necessario. `{Row Number}` è il numero originario del risultato e non cambia ordinando le righe. I dati mancanti vengono indicati nel nome. I precedenti segnaposto minuscoli restano validi. Non inserire l'estensione nel modello: viene aggiunta automaticamente. I caratteri non validi nei nomi dei file (`< > : " / \ | ? *`) vengono rimossi, ad esempio `Agents of the Four Seasons: Dance of Spring` diventa `Agents of the Four Seasons Dance of Spring`.

Se la traccia ha un file audio viene scaricato quello; il video si usa solo quando l'audio manca. I file vengono scaricati dal server europeo di AMQ (`eudist`), molto più veloce dall'Italia; se non risponde o restituisce un errore, vengono provati automaticamente `naedist` e `nawdist`.

Il programma controlla da solo il formato del file di origine: se è già nel formato scelto viene copiato senza conversione, altrimenti (ad esempio per le tracce disponibili solo come video) l'audio viene convertito tramite FFmpeg (incluso nel container), con una possibile ricodifica con perdita di qualità.

Nei file MP3 e AAC vengono scritti i metadati letti dai lettori musicali: titolo (solo il nome del brano oppure `Nome anime - Nome brano`, secondo l'opzione **Titolo nei metadati**), artista, album (il nome dell'anime, nella lingua EN/JP scelta), compositore, anno, genere "Anime" e un commento con tipo di brano, stagione e arrangiatore. Eventuali tag già presenti nel file originale vengono sostituiti.

Con l'opzione **Copertina dell'anime nei metadati** (attiva in modo predefinito) viene inserita anche l'immagine dell'anime come copertina, presa dai siti della colonna **Anime Lists**: prima AniList (usando l'ID AniList oppure, se manca, quello di MyAnimeList), poi Kitsu come riserva. AniDB e ANN non vengono usati perché le loro API richiedono una registrazione. L'immagine viene riutilizzata per i brani dello stesso anime; se nessun sito la fornisce il brano viene scaricato comunque, senza copertina.
Le opzioni web sono salvate sul server nel file `impostazioni-web.json` della cartella delle impostazioni (`config` con Docker, la cartella dei download se avvii `web_app.py` senza `CONFIG_DIR`), insieme a colonne e scelte di anison.online, quindi valgono da ogni browser; i valori salvati nel browser dalle versioni precedenti vengono trasferiti al primo caricamento della pagina. La scheda aperta e la fonte di anison.online restano invece ricordate dal singolo browser; nella GUI desktop sono salvate in `.anime-music-downloader/impostazioni.json` nella cartella utente, insieme a colonne, cartella di destinazione e ultima scheda usata.

### Duplicati e cronologia

I duplicati non vengono scaricati: una traccia viene **saltata** se nella cartella esiste già un file con lo stesso nome oppure se la stessa canzone è già stata scaricata in precedenza e il file è ancora presente. La stessa canzone è riconosciuta tramite l'AMQ Song ID anche quando compare in anime diversi, quindi viene salvata una volta sola. Se cancelli il file, la canzone può essere scaricata di nuovo. I file esistenti non vengono mai sovrascritti.

La finestra **Cronologia download**, aperta con il pulsante **Cronologia** accanto a **Opzioni** (in tutte le schede), elenca, dal più recente, ogni tentativo con data, esito (**Scaricato**, **Saltato** o **Non riuscito**), titolo, artista, anime e nome del file o motivo dell'errore. Si può filtrare per esito e svuotare; svuotarla non cancella i file scaricati. Nella versione web la cronologia è salvata sul server nel file `.cronologia-download.json` della cartella dei download (percorso modificabile con la variabile `HISTORY_FILE`), quindi è condivisa da tutti i browser. Anche nella versione desktop si apre con il pulsante **Cronologia** e viene mostrata anche alla fine di ogni download; è salvata in `.anime-music-downloader/cronologia.json` nella cartella utente. Vengono conservate le ultime 2000 voci.

Le tracce presenti nel database possono essere estratti brevi, non brani completi; alcune potrebbero non avere file disponibili. L'accessibilità dipende dal servizio e dalle sue eventuali limitazioni. Scarica e usa i contenuti soltanto quando disponi dei diritti o delle autorizzazioni necessarie, rispettando le condizioni dei servizi.

## Versione desktop

La GUI desktop funziona senza Docker e offre le stesse funzioni della versione web:

```powershell
python anime_music_downloader.py
```

Servono Python 3 con Tkinter e una connessione a Internet. FFmpeg nel `PATH` è necessario per estrarre l'audio dalle tracce disponibili solo come video.

- scheda **AnisongDB** con ricerca semplice e **Ricerca avanzata** (campi con modalità di confronto, AND/OR, filtri per tipo, broadcast, performance, tipo di anime, intervalli Season e Difficulty);
- pulsante **Colonne** per scegliere e riordinare le colonne; clic sull'intestazione per ordinare;
- doppio clic su una riga per i **dettagli della traccia** (crediti, collegamenti ad ANN, MAL, AniDB, AniList, Kitsu e ai file); con il tasto destro si apre l'audio nel browser per ascoltarlo;
- scheda **anison.online** con classifiche, stagioni, ricerca di brani o anime, novità e link incollati, **Carica altri risultati**, selezione dei primi N brani, **Trova su AnisongDB** e download; con doppio clic su un brano si sceglie tra i candidati o si cerca a mano la traccia. Le scelte fatte a mano valgono per la lista aperta, come nella versione web;
- scheda **Libreria** con i brani della cartella di destinazione, i loro metadati, il filtro dei brani senza copertina, il pulsante **Colonne** per scegliere e riordinare le colonne e i pulsanti **Aggiungi copertina ai selezionati** (anche con doppio clic), **Aggiungi copertine mancanti** (con **Ferma copertine**) e **Cerca traccia...** per scegliere a mano la traccia del brano selezionato; con **Abilita modifica metadati** si attiva **Modifica metadati...** per cambiare a mano i metadati del brano selezionato; la copertina del brano selezionato compare a destra (l'anteprima delle immagini JPEG richiede FFmpeg nel `PATH`);
- **Opzioni** con formato, modello del nome file, lingua EN/JP del nome dell'anime, contenuto del titolo nei metadati e copertina dell'anime; **Cronologia** filtrabile per esito.

I file vengono salvati nella cartella indicata in fondo alla finestra.
