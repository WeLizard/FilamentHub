# FilamentHub plugin — changelog

Newest first. The numbered entry matching the plugin version is used for release notes.

## 0.3.7
- On Windows, opening a link no longer triggers unrelated file access questions. OrcaSlicer asks for Explorer when you first open a link in your browser. The permissions for printer discovery and temporary G-code files stay together in the startup dialog.
- A printer can be linked by its address alone. Type the address on FilamentHub, and Anycubic, Creality, Elegoo, Flashforge, Prusa and Klipper printers are linked at it; the printer no longer has to have an address in its OrcaSlicer profile. For Klipper the port may be left out. The address stays on this computer. Requires the matching website update.
- Bambu Lab: the setup window opens with the address you typed on FilamentHub and asks only for the access code. It names every menu the code can be in (Network, WLAN or LAN Only, depending on the model) and says what to do when the printer shows zeros instead.
- When a printer of any brand cannot be linked, FilamentHub is told why, without its address or codes, so support can name the reason. It used to be told for Bambu Lab only.
- Presets can be imported without an account. In the FilamentHub tab, Import to OrcaSlicer puts a published preset straight into the FilamentHub group, signed in or not. Sign in when you want your presets synced between computers: the presets you imported before are added to your library on the first sync and stay in OrcaSlicer.
- Snapmaker U1: a head that holds filament but has no spool data no longer shows as a white spool; its colour stays unknown until the printer reports one. A head shows its material the way OrcaSlicer now names it: PLA for a SnapSpeed, Silk or Matte spool instead of the made-up PLA HIGH SPEED, so it matches an assigned PLA spool; carbon and glass fibre still show as PLA-CF and PETG-GF.
- Snapmaker U1: a spool of two or three colours shows every colour on FilamentHub, not only the first. A colour list the printer did not update after a colour change on its screen is not used.
- Bambu Lab: printing from the external spool is read the way the printer reports it. The external spool is no longer shown as feeding while the printer is idle, and a print from it is charged to it. H2D, H2C, H2S and X2D now show the slot the active nozzle feeds from.
- QIDI Box: a slot shows the material and colour the Box itself reports, so black PLA is no longer shown as white PLA on newer firmware. A material the plugin cannot name is left unknown.
- Happy Hare: a gate colour with an alpha part (such as 7AADACFF) shows its colour.
- Flashforge: a paused print on the Adventurer 5M series shows as paused, and a printer without a chamber sensor no longer shows a chamber temperature of 0 °C.
- Creality: a printer with a long file list is read instead of being reported unreachable; the SPARKX i7 is given more time to list its filament slots; the tail of a cancelled print is no longer shown as unknown. In a multicolour print sliced in this OrcaSlicer, filament used while the colour was changing is no longer charged to whichever spool happened to be feeding.
- Anycubic: more print stages are recognised (loading the file, heating and preparing on the Kobra X); a cancelled last job shows as failed instead of idle; the ACE slot that feeds is found when the printer leaves its loaded-slot field at -1. The Kobra X built-in four-slot feeder is read: its slots appear on FilamentHub as Built-in 1–4, next to any ACE units.
- Anycubic: a print is charged by the length of filament the printer itself counts, not by the slicer's estimate, so prints from any slicer are counted. A printer that does not send this length is still charged by the estimate of a print sliced in this OrcaSlicer.
- Anycubic, Elegoo and Prusa: a print is no longer counted twice, or in part, when the printer for a moment reports layer 0, no file name or a state FilamentHub does not know.
- Elegoo Centauri Carbon: the filament-unit request is sent only to a printer that reports a connected CANVAS.
- Prusa: a firmware update that adds the printer model is noticed within an hour, without restarting OrcaSlicer.
- Prusa: a printer waiting for an answer on its screen shows as waiting for you at the printer instead of paused. A question before the first layer does not start counting the print, so one cancelled there is not recorded.
- Klipper: prints are deducted again. Since 0.3.0 a printer without Happy Hare was mistaken for a Snapmaker U1, and a finished print said "unclear which slot was printing" even with a single spool chosen.
- Klipper: when Moonraker deducts usage for FilamentHub through its [spoolman] section but cannot reach the site, FilamentHub now warns that the printer's usage is not being deducted.
- A printer whose filament FilamentHub already deducts through FH Edge, Moonraker or OrcaSlicer on another computer is no longer charged a second time by this plugin (Flashforge, Klipper, Creality, Anycubic, Elegoo, Prusa and Snapmaker U1).
- FH Edge and this plugin now share a print. Edge is the main counter. If it goes silent in the middle of a print, for example after a power cut, FilamentHub takes the plugin's count from the moment Edge stopped; when Edge is back, it goes on. Nothing used in between is lost and nothing is charged twice. The other way round works too: OrcaSlicer can be closed, or Edge connected, in the middle of a print. Requires the matching website update.
- A print that could not be counted in full now tells FilamentHub why: the printer did not answer for a while, the spool assignments could not be read from the site, the printer did not report the job's length (a Flashforge Creator 5 never does), or no filament was counted at all. A print counted only in part no longer looks counted in full.
- Filament printed without a chosen spool is no longer lost: the plugin tells FilamentHub how much each slot used, so the spool can be named after the print. Requires the matching website update.
- Flashforge and Klipper: one print is no longer recorded as several that never end. The printer's own progress sometimes steps back a little, and so does Klipper's counter when filament is pulled back at a pause; the plugin took that for a new print. The last minute of a Flashforge print is charged too: the printer stops naming the slot as soon as it is done.
- Flashforge: a reading without the job's length in the middle of a print no longer loses the filament used around it.
- The plugin also sends FilamentHub the name the printer itself gives a slot's filament, such as PLA Matte or PETG HF, where the printer reports one: Bambu Lab, Creality, Elegoo CANVAS, QIDI Box and Snapmaker U1 (type and sub type, such as PLA SnapSpeed). Spools are still matched by material type.
- Bambu Lab: when a multicolour print is cancelled, a colour that had not been printed yet is no longer charged. Its spool used to lose a share of its planned filament by the progress of the whole print.
- Bambu Lab, Klipper and other printers counted by this plugin: one usage report the site cannot accept no longer holds back every report after it. The plugin sets that report aside and goes on counting. A spool deleted in the middle of a print is noted on the print, and the other spools are still charged. Requires the matching website update.

## 0.3.6
- Far fewer OrcaSlicer permission questions. Opening a link, signing in with Google or Yandex, or a spool alert no longer asks each time: OrcaSlicer used to treat every new link as a new program. Links now open through Windows Explorer, which is named once in the question shown when the plugin loads.
- After an update, your printers are no longer asked about one by one in the middle of work. OrcaSlicer forgets every answer when a plugin is updated; the plugin now remembers the printers you allowed and names them in that same single question. A printer you connect for the first time is still asked about once.
- With a Bambu Lab, Anycubic, Elegoo or Prusa printer linked, slicing no longer asks to read a file: the plugin keeps a copy of each slice to count filament, and OrcaSlicer asked about every new slice file. The folder OrcaSlicer slices into is now named in the single question.

## 0.3.5
- A problem report says why the plugin could not reach FilamentHub or a printer: OrcaSlicer's permission was refused, the computer does not trust the site's certificate, a firewall or antivirus blocked the connection, the name was not found, or the request timed out. A run of identical failures is one line, and the line after it says when the connection came back.
- The report starts with the plugin's state: which FilamentHub server it uses, whether you are signed in, whether OrcaSlicer allowed its background work, how many printers of each kind are connected, current connection failures, the Windows build and your time zone. Addresses, keys and access codes are still not included.
- Routine lines no longer fill the log: messages the FilamentHub tab sends on every load, a missing Bambu setup and a printer that keeps reconnecting for the same reason are written once, so a report covers far more of your recent work.
- Bambu Lab: the plugin no longer tells you to check the access code when the printer refused the connection for another reason. Only a refused code says so; any other refusal says to wait a minute and try again, the connection keeps retrying in the background, and the problem report shows the printer's answer.

## 0.3.4
- OrcaSlicer no longer asks for permission on every slice. The plugin keeps its copy of the last few slices under the same few file names and only reads OrcaSlicer's own G-code file, so a permission you gave once still holds on the next slice. Saving the plugin's own files no longer asks again after each OrcaSlicer restart either.
- A slice exported again under another file name is called by the latest name, so a calculation opened on FilamentHub names the file you saved last.
- A Bambu printer whose FilamentHub card was merged into another card (two workshop members had each connected the same printer) moves over to the kept card by itself. The connection keeps working without being set up again, and usage recorded before the merge is still sent and counted once.
- Workshop members no longer get a second card for a printer another member already has. When you search for printers, a Bambu the workshop already has is shown as already added, and a Klipper printer or a printer linked by its own protocol is attached to the existing card on sync. The plugin recognises the machine by a code made from its serial number with the workshop's key; the serial number itself stays on your computer. Requires the matching website update.
- A workshop member who connected the workshop's Bambu printer from their own OrcaSlicer keeps that connection: the plugin shows it as saved and can repair it, instead of asking to pair the printer again.
- Filament profiles you already installed from FilamentHub pick up fixes in how the site writes them: when the site announces such a fix, the plugin downloads each profile once more on the next sync. This brings the fix for profiles that printed at 200 °C nozzle and 60 °C bed instead of the temperatures of the OrcaSlicer profile they are based on. A change you made to a profile in OrcaSlicer is sent to FilamentHub first and is never overwritten. Requires the matching website update.

## 0.3.3
- Elegoo Centauri Carbon: a print is deducted even though the printer goes from printing straight to idle. The plugin closes the job by what the idle printer says of it, or by the time the job had left.
- Anycubic, Elegoo and Prusa: a long print is deducted in parts every five minutes, so a lost end no longer loses the whole print.
- Any printer: filament already counted for a job is kept when the job is gone at the next reading.
- One OrcaSlicer permission question per printer. The plugin asks about the printer's address as a whole before it first connects, so OrcaSlicer no longer asks again for each request and each port: a Klipper printer used to bring five or more questions, one per Moonraker path. Nothing is sent to the printer until you allow it.
- The printer search no longer asks about each socket. Its addresses are fixed and named in the one request the plugin makes when it is turned on; OrcaSlicer shows them there together with the FilamentHub site. Network broadcasts go to the same three addresses OrcaSlicer's own search uses.
- A step the page repeats within a few seconds no longer puts the same OrcaSlicer question on screen twice.
- Fewer repeated OrcaSlicer permission questions for a Bambu printer: after OrcaSlicer refuses the printer's address, or while its question is still unanswered, the plugin waits a minute and a half, then five minutes, then half an hour before it connects again, instead of every five seconds. Acting on the printer in FilamentHub connects at once.
- Bambu setup tells OrcaSlicer's refusal apart from a wrong access code and says which one happened.
- Using one printer's card no longer makes the plugin ask OrcaSlicer about your other printers again, and a renewed sign-in no longer does either.
- A sync no longer asks OrcaSlicer again about a Klipper printer it has just refused or not answered about yet; checking the printer yourself still asks at once.
- The same holds for the Happy Hare and usage-link reads a sync makes right after: a refused Klipper address is left alone for 15 minutes instead of being asked about again on every sync.
- The plugin log says when a printer address or the printer search is waiting for OrcaSlicer's answer, and when a background reader stops reading a printer for that reason. The address itself is not written.
- The printer search stops at the first socket OrcaSlicer refuses instead of trying a dozen more, and is not repeated on its own for 15 minutes; pressing Search asks again.
- One printer, one card: a machine that OrcaSlicer knows under several connection types (an Elegoo Centauri Carbon as ElegooLink, Moonraker and OctoPrint profiles) is reported as one device instead of becoming several printers. The address itself still stays on your computer. Requires the matching website update.
- The package keeps its translations and printer adapters in separate files next to the main module, so Orca Cloud's automatic review can read the plugin's code.
- Every message of the plugin is now translated: Catalan, Czech, German, Spanish, Basque, French, Hungarian, Italian, Japanese, Korean, Lithuanian, Dutch, Polish, Brazilian Portuguese, Swedish, Thai, Turkish, Ukrainian, Vietnamese and Traditional Chinese gained the Bambu setup, low-stock, usage and appearance texts they lacked, Simplified Chinese its last missing line; the sign-in reminder when a printer profile set is installed signed out and the Moonraker address dialog labels no longer show in English or as a raw key.

## 0.3.2
- The "Open site" button opens the domain selected in plugin settings right away. Switching between filamenthub.ru and filamenthub.club no longer needs an OrcaSlicer restart.

## 0.3.1
- Reconnect an existing printer connection with a recovery code from FilamentHub. Recovery uses the same printer and reporting history. This action requires the matching website update.
- Bambu setup collects status across MQTT messages and resumes monitoring when the stream stops delivering printer status.
- New Bambu connections monitor by default. Writing material settings to the printer is an explicit local choice. Existing connections keep their saved settings and access.

## 0.3.0
- Updating the plugin keeps existing printer connections and queued filament reports. Local wheel updates keep the same storage even when the wheel filename changes.
- New printers when you add a printer, found at the address already saved in OrcaSlicer: Anycubic Kobra 3, S1 and X in LAN mode with ACE Pro slots, Creality K1, K2 and newer Ender-3 with CFS slots, Prusa over PrusaLink, Elegoo Centauri Carbon (SDCP, with CANVAS) and Centauri Carbon 2, QIDI, Snapmaker U1, and Klipper printers set up as "Octo/Klipper" or ElegooLink, such as Voron, Sovol, RatRig and Neptune 4. The plugin only reads them and sends no commands; addresses, keys and access codes stay on this computer. Turning on LAN mode takes an Anycubic printer out of your Anycubic cloud account.
- Flashforge Adventurer 5M, AD5X and Creator 5 need less setup: the serial number is found on the network, and the check code is asked for once when OrcaSlicer does not have it.
- Filament usage is deducted while OrcaSlicer is open: Klipper and Happy Hare by the extruder length, QIDI Box from its loaded slot, Snapmaker U1 from the printing head, Creality by the printer's own count. Anycubic, Elegoo and single-spool Prusa count no filament, so they are charged OrcaSlicer's estimate of the job, marked as an estimate. On OrcaSlicer 2.5 and later this needs no change in the print settings. The stretch around a filament or head change is charged to no spool, and a Prusa MMU or XL is not deducted.
- If Moonraker's `[spoolman]` section points at FilamentHub, the plugin does not count the print as well, so it is deducted once.
- Klipper printers show their state on FilamentHub while OrcaSlicer is open: the file, progress, layers and temperatures.
- A print that deducted nothing says why, in its print history on FilamentHub and in an OrcaSlicer notice.
- Bambu: filament printed while the connection was lost is no longer dropped, a print seen only at its start and end is charged in full, and a print whose file cannot be read back is counted from the plugin's copy of the slice it was sent from.
- Bambu LAN setup searches the network by itself, says what went wrong and what to do next, and renews an expired setup code once on its own.
- Presets now appear in OrcaSlicer for people signed in to an account there; before, they were saved to the signed-out user's folder and never showed. If yours never showed up, update and sync once more.
- A failed printer check now says why in the problem report, without the printer's address.
- What is printed while OrcaSlicer is closed is not deducted.
- Support for the new printers is built from their firmware sources and open clients and is not yet confirmed on a printer.
- Requires the matching website update: install this version after the site is updated.

## 0.2.10
- Flashforge Adventurer 5M / 5M Pro, AD5X and Creator 5 / 5 Pro: the plugin reads the printer over your network and shows its state and filament in the printer's material system on FilamentHub. For the AD5X and Creator 5 that is the four material-station slots: which hold filament, and the material and colour set on the printer. For the Adventurer 5M series it is the material set on the printer.
- Nothing has to be typed again: the plugin uses the address, serial number and check code already saved in the printer's connection settings in OrcaSlicer. They stay in OrcaSlicer and are not sent to FilamentHub. Enable LAN mode on the printer first.
- Flashforge filament usage is counted from the slicer's estimate for the job: while OrcaSlicer is open, the plugin follows the print and debits the spool assigned to the slot that is feeding, marking the amount as an estimate. A cancelled job is charged only what was printed, and nothing is charged when the printer leaves a doubt about the feeding slot. After restarting OrcaSlicer, open the FilamentHub tab once so the plugin can pick up the printer's connection again. With OrcaSlicer closed, FH Edge does the same job. Requires the matching website update.
- On the AD5X and Creator 5 / 5 Pro, assigning a spool to a station slot inside OrcaSlicer also sets that slot's material and colour on the printer. The printer shows only its own material names and 24 colours, so the colour becomes the nearest of them, and a slot is left as it is when the printer does not list the spool's material. The plugin reads the slot back and tells you when the printer did not take the change; nothing is sent during a print. This has not been confirmed on every firmware: if the slot stays as it was, set it on the printer's screen.
- Bambu filament usage keeps arriving after you change a linked printer's connection. Before, linking the same printer again could leave every later usage report refused; a plugin already stuck this way recovers on its own after the website update.
- Your FilamentHub sign-in and local printer keys are no longer passed along when a server answers with a redirect to a different address.
- A linked Bambu printer is now recognised by its certificate. If another device answers at the printer's address, the plugin does not send it the LAN access code. Nothing to set up: the certificate is remembered on the next connection, and a replacement issued by Bambu Lab for the same printer is accepted on its own.
- macOS: when the Python built into OrcaSlicer cannot find trusted certificates, the plugin uses the system's certificate file, so it can reach FilamentHub, sign in and import presets. A problem report now says which certificates were used.
- When OrcaSlicer has not yet allowed the plugin to reach a Klipper printer's address, the printer check says so and asks you to approve the request, instead of reporting the printer as unreachable. The new wording arrives with the website update.

## 0.2.9
- Recover can import a local filament preset again after you delete its copy on FilamentHub. Select it in Recover to bring it back as a draft. Existing presets keep their settings and automatic sync respects deletions. Requires the matching website update.
- External links open in your default browser while FilamentHub stays on the current page in OrcaSlicer. This requires the matching website update.
- Google and Yandex sign-in keep their existing browser flow.
- Bambu print file reads retry automatically after a permission denial, so filament usage estimates can resume after you restore printer network access in OrcaSlicer.
- FilamentHub Sync in Speed Dial prepares presets on OrcaSlicer's UI thread before starting the full sync. The preparation window closes once the sync is queued, and the result appears as a notification.
- Pending Bambu usage reports follow the printer connection when a newer OrcaSlicer version moves the plugin to native storage.
- The Bambu usage journal uses a shorter temporary filename so it can be saved in longer Windows profile paths.
- Bambu usage diagnostics distinguish printer file lookup from local journal write failures and limit repeated messages.
- Preset sync recognizes FilamentHub filament presets that OrcaSlicer has already loaded from disk.
- FilamentHub settings explain where to restore a permission denied by OrcaSlicer.

## 0.2.8
- The **Report a problem** button is shown by default; turn off developer mode in the plugin settings to hide it. A choice you already saved is kept.
- Slice reporting is now on until you turn it off in the slicing plugin settings. A choice you already saved is kept.
- Signing in and exporting a problem report no longer ask for the computer's hostname. The background key is labelled **OrcaSlicer** without reading the machine name.
- On current OrcaSlicer builds, the plugin declares access to the two FilamentHub server addresses and background threads through the standard permission dialog. Older builds keep their supported permission flow; local-printer operations can still need separate permission.
- Permission refusals and host errors are respected instead of silently falling back to a smaller request.
- The embedded website has an independent loading and recovery screen for startup failures, with a reload action and a safe diagnostic code. This part is delivered with the website update.

## 0.2.7
- QIDI printers with a QIDI Box: the plugin now reads which slots hold filament, and their material and colour, straight from the printer over your network and shows them in the printer's material system. Nothing is sent to the printer. It needs no extra setup beyond the printer connection you already use; usage is still counted by the printer's own Spoolman connection.
- When a spool or a material on your shelf runs low, OrcaSlicer now shows a notification with the amount left. Each alert appears once, and clicking it opens your Spools on the site. It needs OrcaSlicer 2.5 or later and a signed-in FilamentHub tab.
- Low-stock notifications keep arriving after the 30-minute sign-in of the FilamentHub tab has expired. The tab now issues a separate key for this computer, which can only report and read alerts, never edit your presets. Signing out of the tab revokes it, and if you revoke it on the site the plugin falls back to the tab's sign-in and gets a new key the next time you open the tab.
- A Bambu printer that is switched off is no longer mistaken for OrcaSlicer being closed: FilamentHub keeps showing that the plugin is running and that the printer is not answering.

## 0.2.6
- FilamentHub now tells OrcaSlicer up front that it needs a background thread, so the permission question appears once when the plugin loads instead of when you first open its tab. If you answer "No", OrcaSlicer does not load the plugin.
- The plugin no longer saves quotation PDFs or opens any program for them. A quotation is previewed and printed inside the FilamentHub tab: press Print and choose Save as PDF to get a file. In the workspace, Open in browser opens the quotation on the site after you sign in.
- The browser and FTP modules are no longer loaded at start-up; each is used only by the action that needs it (opening a sign-in or wiki link, reading a Bambu printer's files over your network).
- The plugin always connects to the FilamentHub server chosen in its settings (filamenthub.ru or filamenthub.club). It no longer reads a server address from the environment.

## 0.2.5
- On OrcaSlicer builds with the plugin preset API (2.5.0-alpha and later), imported and synchronized presets now appear in the preset selectors right away, with no restart. Your selection and unsaved edits are kept.
- Printer and print profiles installed or recovered from FilamentHub appear right away too, on the same builds.
- On older builds, or if OrcaSlicer rejects the reload, FilamentHub still tells you that a restart is needed.
- FilamentHub now follows OrcaSlicer's interface language in its tab, settings and messages. Before, it could not read that language, so the page followed the system default and plugin messages were in English.
- OrcaSlicer reports Catalan, Basque and Hungarian as English and Traditional Chinese as Simplified Chinese, so FilamentHub shows those languages the same way.
- Saving a filament or process preset in OrcaSlicer now syncs it to FilamentHub automatically when **Sync automatically** is on. Several saves in a row are combined, and OrcaSlicer is never held up by the upload. Machine profiles are not synced by a save.
- Sync problems and "restart needed" notices now appear as OrcaSlicer notifications, so you see them with the FilamentHub tab closed.
- New **FilamentHub Sync** action in Speed Dial: starts a full sync and reports the result as a notification.
- Problem reports now include the OrcaSlicer version.
- OrcaSlicer asks once for permission to create a background thread. FilamentHub asks when you open its tab, and if you answer "No" it says so instead of silently skipping the sync. Background features such as the Bambu observer wait until the permission exists.
- Before reloading presets, FilamentHub checks that OrcaSlicer lists the FilamentHub bundle; if not, it keeps the restart message and records why.

## 0.2.4
- Open My Spools when the FilamentHub tab starts; the catalog remains available from its own tab.
- Choose FilamentHub or OrcaSlicer appearance for the embedded page. OrcaSlicer appearance follows the host's light and dark colors.
- After a local printer connection drops, reconnecting starts with fresh printer information and resumes material-use estimates from a new observed baseline.
- Save a quotation PDF to your Downloads folder and open it in your PDF viewer straight from the embedded FilamentHub page.

## 0.2.3
- G-code made with the FilamentHub slicing plugin selected now always carries the identifiers of the FilamentHub profiles it used, even when sending slice details is off. FilamentHub can then recognise your materials when you open that file in the calculator. Nothing is sent without the existing option.
- A failure while adding these identifiers never affects the exported or uploaded file.
- New slices reach the open FilamentHub tab as soon as they are ready, and the tab checks once when it opens, when you sign in and when you return to it. It no longer asks the plugin every few seconds.
- Using a slice from OrcaSlicer in the FilamentHub calculator now works for prints of any size. Only a small summary of the slice is sent to FilamentHub, so the full G-code never leaves your computer, and each plate of a multi-plate project becomes its own calculation.
- While a long slice is being read, its entry in the list shows the progress, and reading it no longer holds up synchronization.

## 0.2.2
- Synchronized filament presets now appear for every printer. A preset created from a copy of a vendor profile (for example Bambu X1 only) is no longer hidden on other machines.
- Presets sent from OrcaSlicer to FilamentHub keep every value they print with, including the ones inherited from a vendor profile other users may not have.
- Existing FilamentHub presets are refreshed once after the update.

## 0.2.1
- Keep saved Bambu LAN credentials when the FilamentHub connection needs repair. Reconnect verified same-account bindings without re-entering the access code.
- Preserve damaged connection files and distinguish LAN access errors from FilamentHub connection errors.
- Report synchronized files separately from presets actually loaded by OrcaSlicer.

## 0.2.0
- Track estimated Bambu filament use over LAN without a Bambu Cloud account. Usage follows the completed G-code layers, updates the assigned spool automatically, and remains clearly labelled as an estimate.
- Keep partial Bambu usage when a print is cancelled, start from a spool assigned during an active print, and preserve pending accounting across restarts or temporary FilamentHub outages without charging the same material twice.
- Optionally send completed OrcaSlicer slices to FilamentHub for production calculations, quotes, and orders. Reports wait safely when signed out or offline and no longer block plugin activation, slicing, export, or sending a job to the printer.
- Explain the slice reporter before it is enabled: what stays on the computer, which slice details are sent, and that the full G-code is uploaded only after an explicit calculation request.
- Restore **Check materials** for Bambu, **Check printer** for Happy Hare, and immediate delivery of a saved slot assignment to a supported printer.
- Fix Bambu LAN setup on current OrcaSlicer builds. Connecting again needs only the printer address and LAN access code; search runs only when requested and always ends with a clear result.
- Make synchronization quieter and easier to understand: automatic sync stays silent when nothing changed, warnings identify the affected presets, and pending printer connections use a calm action instead of an error.
- Add plugin settings for server choice, automatic synchronization, success notifications, and developer mode. Problem reports can include a redacted plugin log.
- Translate Bambu setup, connection results, synchronization messages, and other native plugin screens across OrcaSlicer's supported languages.
## 0.1.10
- Opening the FilamentHub tab no longer creates a local Python socket. The familiar plugin toolbar and embedded catalog remain intact, including navigation, sign-in, sync and recovery. An unavailable site gets a localized retry screen instead of a raw browser error. Local printer credentials use a separate host-owned dialog, while external sign-in uses a short-lived server handoff; neither path starts a local HTTP server.
- Opening Bambu setup no longer searches the local network automatically. Saved and current-profile addresses remain available, while network discovery starts only when you choose **Search local network**.
- If OrcaSlicer denies a socket requested by an explicit local action, the remote catalog remains usable and explains that no printer or account data changed.

## 0.1.9
- Saving a supported material assignment can immediately deliver that exact committed slot to Bambu LAN or Happy Hare. The material check now only reads and uploads current printer observations, and offline or uncertain delivery remains explicit.
- Checking and applying Bambu materials now finds the saved LAN connection using the same local source as its telemetry, without pairing the printer again.
- Local connection dialogs follow the FilamentHub style and temporarily hide the embedded setup wizard, so only one setup window is visible.
- Bambu LAN readings now preserve received printer status when waiting for a later report times out. Missing AMS information is kept separate from an explicitly empty feed system.
- Printer setup now searches the local IPv4 network for Bambu LAN, Moonraker and OctoPrint announcements. Saved connections and OrcaSlicer profiles remain available as clearly identified hints.
- A discovered printer can be added or attached to an existing card. Bambu setup fills its local address and serial number, then asks for the LAN code; Moonraker asks for a local API key when required. Addresses and credentials stay on the computer.
- Going back, selecting another printer or retrying a connection preserves the selected device and saved printer settings. Interrupted searches offer a calm retry and manual setup.

## 0.1.8
- Printers can now be connected or reattached through one verified setup flow without requiring a saved OrcaSlicer printer preset, while unlinking preserves the physical printer and its assignments.
- Happy Hare reports exact observed spools separately from saved assignments and shares one printer map with connections running without OrcaSlicer. Applying a map requires the printer's matching FilamentHub inventory.
- Happy Hare and Bambu LAN can now report read-only NFC/RFID tag evidence through a provider-neutral identifier without changing assignments or creating inventory.
- Bambu LAN observations are now pinned to the responding printer with an account-scoped identity token, preventing an address change or duplicate local binding from updating the wrong printer without uploading its serial number.
- Plugin storage is now initialized from OrcaSlicer's native load callback, and unload fully retires the background worker, Bambu observer and loopback server without sending a delayed Bambu update afterward.
- Every server upload, printer command and persistent-state write is now tied to the plugin lifecycle that authorized it. Unload retires fan-out printer probes and in-flight Bambu observations before they can begin another operation. An interrupted fresh Bambu pair removes the invalidated local binding and durably schedules revocation of its exact new token after a temporary network failure.
- Large device-status reports are now delivered in retry-safe bounded chunks, and an interrupted report is shown as a warning instead of being mistaken for a completed sync.

## 0.1.6
- Local profile identity is now stable across Windows and Linux, allowing the release checks and synchronization to use the same saved OrcaSlicer profile paths on every supported platform.

## 0.1.5
- Synced material presets now retain their exact FilamentHub preset and version identity when OrcaSlicer saves them. Allowed local edits survive the following synchronization, including settings introduced by newer OrcaSlicer builds.
- **Save As** creates a separate private draft instead of modifying the managed source, and unsaved editor changes are never uploaded.
- FilamentHub version choices are synchronized exactly. Editing another author's managed preset creates a personal preset derived from that specific version rather than changing the shared source.
- The new Recovery Center restores only the managed machine and print profiles you explicitly select and can quarantine individual managed copies without touching original or user-owned presets.
- Synchronization follows OrcaSlicer's current account folder, presents material presets as `Type • Brand • Name`, and shuts down its background services cleanly with the plugin lifecycle.
- The native interface is localized for all 23 OrcaSlicer languages, while the embedded page is restricted to trusted FilamentHub navigation and browser-based sign-in.

## 0.1.4
- The new Recovery Center scans local FilamentHub-managed machine and print profiles, restores only profiles you explicitly select, and can quarantine individual managed copies without touching original, built-in, user-owned, or differently scoped OrcaSlicer presets.
- Preset sync no longer writes into a stale signed-in account folder after OrcaSlicer switches back to its default local profile.
- Synced filament presets use the recognizable `Type • Brand • Name` label in OrcaSlicer without changing their names on FilamentHub.
- Plugin-owned workers, the local Bambu observer and loopback shell now follow OrcaSlicer's capability lifecycle and stop on cancellation/unload; older OrcaSlicer builds retain the existing registration fallback.
- The embedded page can no longer navigate its iframe or open a popup to another site. Internal FilamentHub routes and external-browser OAuth remain available.
- The native FilamentHub plugin interface is now fully localized for all 23 languages available in OrcaSlicer, including navigation, synchronization, recovery, connection status, Bambu LAN controls and error messages.
- The embedded FilamentHub site now receives a supported language explicitly: Russian and Chinese follow OrcaSlicer, while other OrcaSlicer languages open the English site instead of showing a maintenance page.

## 0.1.3
- Local filament presets imported from OrcaSlicer now keep the same FilamentHub identity after a rename, while **Save As** remains a separate profile.
- Sync handles every imported preset independently: rejected items remain available for retry, and profiles that need your review are reported instead of being silently treated as complete.
- Print-profile compatibility fields from current OrcaSlicer nightlies are normalized before upload, preventing an entire profile batch from being reported as failed.
- The catalog-wide **Sync** action now reports filament presets, printer configurations and print profiles separately, follows the user's sync permissions for each direction, and keeps printer-bundle restore as an explicit action on the selected printer.
- Interrupted profile scans no longer finalize a partial snapshot, and a single rejected profile no longer prevents valid profiles in the same batch from synchronizing.
- Bambu LAN status now sends changes plus a lightweight heartbeat and respects server backoff, reducing repeated traffic without losing the live connection state.

## 0.1.2
- Presets that OrcaSlicer silently refused now load. A single value in a shape the slicer cannot read used to cost the whole preset while the file sat on disk looking synchronised; values are now sent in a shape it accepts, and settings the plugin does not recognise travel through untouched.
- The same fix applies to printer and print profiles.
- A profile is checked before it is written, so a working file is never replaced by one the slicer cannot load. A damaged local file is restored from FilamentHub instead of sending the damage back.
- The **FilamentHub** tab in the filament list now shows only what is actually synchronised. Files left behind by older plugin versions move into a private folder inside OrcaSlicer's data directory, so nothing is deleted and anything can be brought back.
- The log now separates what you asked to synchronise, what is on disk and what OrcaSlicer really loaded, including profiles waiting for a restart.

## 0.1.1
- Saved material assignments can be previewed in **My Filaments** and explicitly applied to editable Bambu AMS slots through the paired local connection; RFID trays, stale previews and assignments during active prints are left untouched.
- Bambu LAN connections now survive plugin package updates and are reported as live only after real printer data has been received.
- Physical printers, their OrcaSlicer machine configurations and compatible print profiles now stay connected without collapsing different network printers or filling FilamentHub with duplicate factory profiles.
- Happy Hare v4 assignments can be checked from **My Filaments**. The plugin compares the real local gate map with FilamentHub and lets you explicitly choose the direction; unknown or conflicting spools are never changed automatically.
- Completed slices now carry stable FilamentHub material, print-profile and printer-profile identities into calculations and print history without relying on OrcaSlicer profile names.
- Printer addresses and API keys remain local to OrcaSlicer. FilamentHub receives only the normalized observations needed for matching, recommendations and spool tracking.

## 0.1.0
- A printer card can now explicitly restore its FilamentHub-managed OrcaSlicer machine and print profiles. Existing unmanaged profiles are never overwritten.
- Automatic machine and print profile reporting remains one-way; restoration happens only when you request it and requires an OrcaSlicer restart.
- Native plugin messages now include English, Russian, Simplified Chinese and Traditional Chinese, with per-message English fallback for other OrcaSlicer languages.
- OrcaSlicer builds with Plugin Pages support open FilamentHub as a native tab with its own icon; existing builds keep the separate catalog window.

## 0.0.9
- Follows OrcaSlicer's interface language for connection and error messages, with a fallback for older builds.
- Uses OrcaSlicer's private plugin storage and preset APIs when available instead of reopening host files.
- Reuses background workers and shuts down its local bridge cleanly, reducing permission prompts and exit hangs on current plugin-system builds.

## 0.0.8
- Fixed the plugin connecting to the wrong address, which left it unable to reach FilamentHub. If 0.0.7 did nothing for you, this is why.

## 0.0.7
- The print calculator on FilamentHub now picks up what you slice in OrcaSlicer: choose a slice and it is counted as if you had uploaded the file yourself. Switch it on once by choosing FilamentHub in the process settings, in the "Slicing Pipeline Plugin" field.

## 0.0.6
- Fixed import and sync breaking after OrcaSlicer's plugin audit blocked reading the app config.
- Your printer and print profiles now reach FilamentHub during sync, so the site knows which machine a spool or material belongs to. Only your own profiles, each one again only after you change it; printer host passwords and API keys never leave your computer. Nothing is written into your slicer profiles.
- FilamentHub now knows which machine you have selected in OrcaSlicer and offers it in the catalog instead of asking you again.
- New "Recover" button finds filament presets left on this computer — including ones from earlier OrcaSlicer versions and other accounts — and lets you choose which to upload as drafts. Sync can also do this automatically, uploading each preset once.
- Sync reports its result in the window instead of a dialog, and the catalog shows a loading indicator.
- New "Log" button copies the plugin's diagnostic log so you can attach it to a beta report. The log is capped in size and your home folder is replaced with ~ before anything is written.
