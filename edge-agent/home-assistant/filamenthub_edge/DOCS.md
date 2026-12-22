# FilamentHub Edge

## Русский

### Установка

Нужны Home Assistant OS с магазином приложений и доступ к принтерам по локальной
сети. Для Home Assistant Container тот же Edge запускается отдельным Docker
контейнером. HACS для этого приложения не используется.

1. Откройте **Настройки → Приложения → Установить приложение → меню → Репозитории**.
2. Добавьте `https://github.com/WeLizard/filamenthub-edge-home-assistant`, найдите **FilamentHub Edge**
   и нажмите **Установить**. Для установки из репозитория должен быть опубликован
   образ соответствующей версии; наличие исходников ещё не означает выпуск.
3. На вкладке **Конфигурация** оставьте HTTPS-адрес FilamentHub, добавьте
   подключения принтеров и сохраните. Если форма не сохраняет поля, откройте
   **меню → Текстовый редактор**. Затем на вкладке **Информация** нажмите **Запустить**.
4. Для постоянной работы включите **Автозагрузка**. Проверьте **Журнал** и обновите
   карточку принтера в FilamentHub: должны появиться данные слотов, а не только
   отметка об успешном подключении.

SSH, входящие порты, доступ к Supervisor API и отключение защиты не нужны.
При запуске Edge подготавливает своё локальное хранилище и продолжает работу
без прав администратора. Ключи Moonraker остаются в HA.

### Подключение принтеров

Одно приложение обслуживает несколько принтеров: добавьте каждому запись в
`connections`. Сейчас поддерживаются Moonraker с Happy Hare (`happy_hare`) и
прямая подача Klipper (`legacy`). Предел конфигурации — 32 подключения; реальная
нагрузка зависит от устройства.

В настройках системы подачи принтера в FilamentHub создайте код подключения
Edge. Укажите его вместе с локальным адресом Moonraker и, если нужен, API-ключом.
После первого успешного подключения удалите одноразовый код из настроек HA.
Новый код используйте только для обновления доступа к тому же принтеру.

Пример для двух принтеров; замените адреса и коды своими:

```yaml
filamenthub_url: https://filamenthub.ru
sync_interval: 30
allow_insecure_cloud: false
connections:
  - id: workshop-mmu
    name: Мастерская
    enabled: true
    adapter: moonraker
    material_provider: happy_hare
    moonraker_url: http://192.168.1.20:7125
    moonraker_api_key: ""
    pairing_code: FH-XXXXX-XXXXX
  - id: office-printer
    name: Офис
    enabled: true
    adapter: moonraker
    material_provider: legacy
    moonraker_url: http://192.168.1.21:7125
    moonraker_api_key: ""
    pairing_code: FH-YYYYY-YYYYY
```

После изменения настроек сохраните их и перезапустите приложение. Не меняйте
`id`: с ним связаны доступ, сохранённое состояние и очередь событий принтера.
`enabled: false` приостанавливает только выбранное подключение. Удаление записи
из настроек не удаляет её сохранённые данные; для возобновления верните тот же
`id`. Недоступность одного принтера не останавливает остальные.

Состояние хранится в локальном томе `/data`. Edge получает назначения катушек
из FilamentHub, но наблюдения принтера не заменяют их автоматически. Пустой слот
или неизвестная катушка не снимают ваше назначение.

Если к принтеру подключён и плагин в OrcaSlicer, расход считают оба, а
списывается он один раз. Главный — Edge. Если Edge молчит больше шести минут,
сайт берёт счёт плагина с того места, где Edge остановился. Когда Edge вернётся,
он продолжит.

Для Happy Hare обмен катушками и назначениями использует штатную интеграцию
Spoolman в Moonraker: сначала выполните
[настройку принтера](https://github.com/WeLizard/FilamentHub/tree/main/edge-agent#installation).
При настроенном Spoolman или неизвестном состоянии этой интеграции Edge не
создаёт второй поток расхода. Самостоятельный учёт возможен только при
подтверждённом отсутствии native Spoolman, выключенной поддержке Spoolman в
Happy Hare и однозначных данных о счётчике и активной назначенной катушке.
По умолчанию команды принтеру выключены. Запись NFC/RFID не выполняется.

#### Flashforge Adventurer 5M / 5M Pro, AD5X, Creator 5 / 5 Pro

Включите на принтере режим LAN в настройках сети и запишите показанный там код
проверки и серийный номер из сведений об устройстве. В облачном режиме локальный
API выключен, а при возврате в LAN код проверки может смениться.

```yaml
- id: creator5
  name: Creator 5 Pro
  adapter: flashforge
  printer_url: http://192.168.1.40
  serial_number: СЕРИЙНЫЙ-НОМЕР
  check_code: КОД-ПРОВЕРКИ
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние принтера и текущее задание. У AD5X и Creator 5 — четыре
слота станции материалов: есть ли пруток, материал и цвет, заданные на принтере;
у Adventurer 5M / 5M Pro — материал единственной катушки (нужна прошивка 2.x
или новее).

Принтер не измеряет расход: он сообщает оценку слайсера на всё задание. Edge
умножает её на прогресс печати и списывает с катушки, назначенной слоту, который
сейчас подаёт, с пометкой «оценка». Если подающий слот под сомнением или оценки
нет, ничего не списывается.

#### Anycubic Kobra 3, Kobra S1, Kobra X

Включите на экране принтера режим LAN. В этом режиме принтер отвязывается от
облачной учётной записи Anycubic, и выключение режима привязку не возвращает.
Больше ничего вводить не нужно: логин своего брокера принтер выдаёт сам, Edge
спрашивает его заново при каждом чтении и нигде не сохраняет.

```yaml
- id: kobra-s1
  name: Kobra S1
  adapter: anycubic
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние принтера и текущее задание, а с ACE Pro — слоты блоков:
есть ли пруток, материал, цвет, остаток и какой слот подаёт. Принтер на прошивке
Rinkhals подключайте как принтер на Klipper (`adapter: moonraker`).

Длину израсходованного прутка считает сам принтер, по ней Edge и списывает
катушку слота, который подаёт. На живом принтере это подключение ещё не
проверено.

#### Bambu Lab

На экране принтера откройте настройки сети и запишите код доступа и IP-адрес;
серийный номер — в сведениях об устройстве. Режим «Только LAN» не обязателен.

```yaml
- id: p1s
  name: P1S
  adapter: bambu
  printer_url: 192.168.1.50
  serial_number: СЕРИЙНЫЙ-НОМЕР
  access_code: КОД-ДОСТУПА
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge держит одно соединение с принтером и передаёт его состояние, текущее
задание, все слоты AMS и внешнюю катушку: есть ли пруток, материал, цвет,
остаток, который измерил принтер, и метку катушки Bambu. Принтеру Edge
отправляет только запрос состояния, один раз на соединение. Материал слота с
сайта задаётся через плагин в OrcaSlicer.

Принтер не измеряет расход. Edge читает с принтера файл текущего задания и берёт
из него оценку слайсера по каждому прутку, ведёт её по слоям или по прогрессу
печати и списывает с катушек, назначенных слотам, из которых печатает задание, с
пометкой «оценка». С отменённого задания списывается только напечатанное. Если
файл задания на принтере не найден, катушка Bambu с меткой учитывается по
остатку, который сообщает принтер, а остальные не списываются. Часть задания до
запуска Edge или во время обрыва связи Edge не считает. Если за тем же принтером
следит и плагин в OrcaSlicer, эту часть сайт возьмёт у него. Дважды ничего не
списывается.

Edge запоминает сертификат, который принтер показал, когда впервые принял код
доступа. Если позже по этому адресу ответит другое устройство, код доступа ему
не отправляется, а причина попадает в журнал. После замены принтера или его
платы дайте подключению новый `id`.

#### SDCP: Elegoo Centauri Carbon и другие принтеры на SDCP

Принтеры на открытом протоколе SDCP подключаются по адресу, пароль не нужен.
Edge сам узнаёт номер платы принтера.

```yaml
- id: carbon
  name: Centauri Carbon
  adapter: sdcp
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние печати и текущее задание. С CANVAS на прошивке 1.2 или
новее — ещё и четыре слота каждого блока: есть ли пруток, материал и цвет, как их
видит принтер, и какой слот сейчас подаёт; без CANVAS — катушку на держателе.
Принтеру Edge отправляет только запросы чтения.

Расход принтер не считает, но хранит файл печати. Когда печать закончилась, Edge
читает этот файл с принтера и списывает с катушек столько, сколько напечатано, с
пометкой «оценка». Поэтому расход появляется после печати, а не по ходу. Если за
два часа файл прочитать не удалось, печать остаётся несписанной, и сайт
показывает причину.

#### Elegoo Centauri Carbon 2

Centauri Carbon 2 говорит не по SDCP, а по своему MQTT-интерфейсу Elegoo. Нужен
адрес и код доступа с экрана принтера; если код не меняли, строку `access_code`
можно не писать.

```yaml
- id: carbon2
  name: Centauri Carbon 2
  adapter: elegoo_mqtt
  printer_url: 192.168.1.61
  access_code: КОД-ДОСТУПА
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние печати, текущее задание и слоты CANVAS (без CANVAS —
материал единственной катушки). Edge только читает принтер. Расход списывается
после печати по файлу на принтере, как у принтеров на SDCP.

#### Creality на стоковой прошивке

Принтеры Creality подключаются по адресу, пароль не нужен. Принтер с Moonraker
подключайте как `moonraker`.

```yaml
- id: k1c
  name: K1C
  adapter: creality
  printer_url: 192.168.1.62
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние печати, текущее задание и слоты CFS: материал, цвет и
остаток, как их видит принтер. Edge только читает принтер. Длину израсходованного
прутка считает сам принтер, по ней Edge и списывает катушку слота, который подаёт.
Если печать переключила цвет и вернулась обратно между двумя опросами, этот кусок
спишется с одной катушки.

#### Prusa через PrusaLink

Подходят MK4/MK4S, MK3.5, MK3.9, XL, CORE One, MINI и MK3S с Prusa-Link. Включите
PrusaLink на принтере: **Settings → Network → PrusaLink**. Там же показан пароль.
Для MK3S в поле `password` введите API-ключ из настроек Prusa-Link. Строка
`username` нужна, только если вы меняли имя пользователя.

```yaml
- id: mk4s
  name: MK4S
  adapter: prusalink
  printer_url: 192.168.1.63
  password: ПАРОЛЬ
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge передаёт состояние печати и текущее задание, а у принтера с одним соплом и
без MMU — ещё и материал. Слоты MMU3 и инструменты XL принтер не сообщает. Edge
только читает принтер. С одной катушкой расход списывается после печати по файлу
на принтере, подходит и обычный, и двоичный G-код. С MMU и на XL расход не
списывается: принтер не говорит, какая катушка подаёт.

### Обновлять назначения без Orca

Для Happy Hare 4.2 в режиме **pull** доступна настройка `auto_refresh: true` у
подключения. Сначала вручную установите
[happy_hare_refresh.cfg](https://github.com/WeLizard/FilamentHub/blob/main/edge-agent/src/filamenthub_edge/templates/happy_hare_refresh.cfg)
в папку конфигурации Klipper, подключите его после Happy Hare через
`[include happy_hare_refresh.cfg]` и перезапустите Klipper, когда принтер свободен.
Оба раздела макросов обязательны; имеющиеся пользовательские обёртки
`MMU_GATE_MAP` требуют предварительной проверки совместимости. Edge не устанавливает
файл и не перезапускает принтер. Затем включите настройку и перезапустите приложение.

Edge получает последние назначения с обычным интервалом синхронизации и запускает
только защищённое штатное обновление. Печать, пауза и неизвестное состояние
откладывают применение, включая поздний ответ Moonraker. Нет связи с сайтом,
отозвано подключение, чужой ключ катушек, другой hostname/принтер, нет защиты или
режим не pull — обновление блокируется. Режим подачи автоматически не меняется.
В журнале и `--status` видны `pending`, `deferred`, `blocked`, `applied` и причина.
Успех подтверждается чтением карты, а не HTTP-ответом команды. Последние изменения
переживают перезапуск. Расход и остаток по-прежнему ведёт native Spoolman; изменение
остатка само по себе не запускает обновление. Начальный вес и зарегистрированные
метки входят в обновляемые свойства. Проверьте на своём принтере обновление в
простое, ожидание во время печати/паузы и восстановление после них.

### Обновление и восстановление

Используйте кнопку **Обновить**, когда HA предложит новую версию. Сначала
прочитайте список изменений и включите приложение в резервную копию. Выполняйте
обновление и резервное копирование, когда принтеры не печатают: холодная копия
ненадолго останавливает Edge. На корректное завершение отведено до 210 секунд.
Перезапуск и замена контейнера сохраняют идентификаторы узла и подключений,
доступ и неподтверждённые события в `/data`; повторное подключение не требуется.

Не удаляйте приложение ради обновления и не запускайте одновременно второй
Edge из той же резервной копии. Копия восстанавливает прежний узел, а не создаёт
новый. Храните её безопасно — она содержит локальные ключи. После восстановления
проверьте подключения и очереди перед возобновлением печати.

- **Образ не скачивается:** проверьте, опубликована ли точная версия в GHCR
  для вашей архитектуры. Не вводите пароль FilamentHub в настройках реестра
  и не подставляйте непроверенный образ.
- **Приложение работает, но принтера нет:** проверьте список `connections`,
  сохранение настроек и перезапуск. Нужен адрес принтера, не `localhost` и не HA.
- **PairingRequired / AuthenticationError:** создайте новый код для того же
  принтера, замените только код, сохраните и перезапустите. Сохраните прежний `id`.
- **ProviderUnavailable:** проверьте адрес Moonraker и его ключ. Не отключайте
  авторизацию; другие подключения продолжат работать.
- **ConfigurationError / StateError:** исправьте указанную настройку или
  восстановите исправную резервную копию. Не удаляйте файлы состояния для запуска.

Принтеры и катушки доступны на сайте FilamentHub. Здесь находятся настройки и
журнал Edge; отдельных сущностей HA и встроенной панели управления пока нет.

## English

### Install

Requires Home Assistant OS with the Apps store and network access to your
printers. Home Assistant Container users can run the same Edge image as a
separate Docker container; HACS is not the installation path for this app.

1. Open **Settings → Apps → Install app → menu → Repositories**.
2. Add `https://github.com/WeLizard/filamenthub-edge-home-assistant`, then open **FilamentHub Edge**
   in the store and select **Install**. The matching public image must have been
   released; a repository checkout is not a published release.
3. Open **Configuration**, keep the HTTPS FilamentHub address, and add the
   printer entries below. Use HA's **Edit in YAML** option if its form does not
   expose the connection list. Save, then select **Start** on the information tab.
4. Keep **Start on boot** enabled. Check **Log**, then refresh the printer card
   in FilamentHub and verify actual slots/observations, not just a paired label.

No SSH, HACS, inbound ports, Supervisor API permission or disabled protection
mode is needed. Edge starts with a brief local storage bootstrap, then runs as
an unprivileged user; Moonraker credentials stay on this host.

### Add printers

One Edge app serves multiple printers on the local network. Add one item to
`connections` for each printer, without installing a separate app. The current
Moonraker adapter supports Happy Hare and direct Klipper feed. This runtime bounds
the configuration to 32 connections; usable capacity depends on the host.

Create an Edge pairing code for the printer's material system in FilamentHub,
paste it into that connection, and enter its local Moonraker address. The app keeps printer and
slot observations synchronized while storing the cloud token and cached spool
assignments only in Home Assistant's local `/data` volume.
After the first successful pairing, clear the one-time code from the app options.
Paste a newly issued code only when rotating the same binding.

If the OrcaSlicer plugin is connected to the printer too, both count its filament
and it is charged once. Edge is the main one. If Edge is silent for more than six
minutes, the site takes the plugin's count from where Edge stopped. When Edge is
back, it goes on.

Example configuration (add entries with distinct IDs, addresses and pairing codes):

```yaml
filamenthub_url: https://filamenthub.ru
sync_interval: 30
allow_insecure_cloud: false
connections:
  - id: workshop-mmu
    name: Workshop MMU
    enabled: true
    adapter: moonraker
    material_provider: happy_hare
    moonraker_url: http://192.168.1.20:7125
    moonraker_api_key: ""
    pairing_code: FH-XXXXX-XXXXX
  - id: office-printer
    name: Office printer
    enabled: true
    adapter: moonraker
    material_provider: legacy
    moonraker_url: http://192.168.1.21:7125
    moonraker_api_key: ""
    pairing_code: FH-YYYYY-YYYYY
```

Save the app options and restart after adding or changing entries. Keep each
connection's `id` stable: it selects its private state and retry queue. Set
`enabled: false` to pause one connection. Removing an item does not delete its
credentials or queued events; restore the same ID to resume. One offline printer
does not block the others. Preserve the app's `/data` volume across restarts.

Choose `happy_hare` for an MMU managed by Happy Hare or `legacy` for a direct
Klipper feed. The app can report replay-protected filament usage when Moonraker
provides an unambiguous counter and active desired spool. Printer commands default
to off; Edge never writes RFID/NFC tags.

#### Flashforge Adventurer 5M / 5M Pro, AD5X, Creator 5 / 5 Pro

Enable LAN mode in the printer's network settings and note the check code shown
there and the serial number from the device information. Cloud mode switches the
local API off, and returning to LAN mode can change the check code.

```yaml
- id: creator5
  name: Creator 5 Pro
  adapter: flashforge
  printer_url: http://192.168.1.40
  serial_number: SERIAL-FROM-PRINTER
  check_code: CHECK-CODE-FROM-PRINTER
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the printer state and current job. On the AD5X and Creator 5 it
reports the four material-station slots: whether filament is loaded, plus the
material and colour set on the printer; on the Adventurer 5M / 5M Pro, the single
spool's material (firmware 2.x or later is required).

The printer measures no filament; it reports the slicer's estimate for the whole
job. Edge scales that estimate by the print progress and debits the spool
assigned to the slot that is feeding, marking the amount as an estimate. Nothing
is charged when the feeding slot is in doubt or the printer gives no estimate.

#### Anycubic Kobra 3, Kobra S1, Kobra X

Turn on LAN mode on the printer's screen. In LAN mode the printer leaves your
Anycubic cloud account, and turning the mode off does not link it back.
Nothing else has to be entered: the printer hands out the login of its own
broker, and Edge asks for it again on every read and never stores it.

```yaml
- id: kobra-s1
  name: Kobra S1
  adapter: anycubic
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the printer state and current job and, with an ACE Pro, the slots
of each unit: whether filament is loaded, the material, colour, what is left and
which slot is feeding. A printer running Rinkhals connects as a Klipper printer
(`adapter: moonraker`).

The printer counts the filament it has used, and Edge charges that length to the
spool in the slot that feeds. This connection has not been tried on a printer yet.

#### Bambu Lab

On the printer's screen, open the network settings and note the access code and
the IP address; the serial number is in the device information. LAN-only mode is
not required.

```yaml
- id: p1s
  name: P1S
  adapter: bambu
  printer_url: 192.168.1.50
  serial_number: SERIAL-FROM-PRINTER
  access_code: ACCESS-CODE-FROM-PRINTER
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge keeps one connection to the printer open and reports its state, the current
job, and every AMS slot and external spool: whether filament is loaded, its
material and colour, the amount the printer measured as remaining, and the tag of
a Bambu spool. It asks the printer for its status once per connection and sends
it nothing else. Setting a slot's material from the website still goes through
the OrcaSlicer plugin.

The printer measures no filament. Edge reads the running job's file from the
printer for the slicer's estimate of each filament, follows it by layer or by
print progress, and debits the spools assigned to the slots the job feeds from,
marking the amounts as estimates. A cancelled job is charged what was printed.
When no file on the printer matches the job, a Bambu spool with a tag is
followed by the remaining weight the printer reports, and other spools are not
charged. The part of a job before Edge started, or while the link was down, is
not counted by Edge. If the OrcaSlicer plugin watches the same printer, the site
takes that part from it. Nothing is charged twice.

Edge remembers the certificate the printer showed when it first accepted the
access code. If another device later answers at that address, it does not
receive the access code and the log says why. After replacing the printer or its
mainboard, give the connection a new `id`.

Happy Hare inventory and assignments use Moonraker's native Spoolman integration.
Follow the [printer setup guide](https://github.com/WeLizard/FilamentHub/tree/main/edge-agent#installation)
before relying on spool identity. When native Spoolman is configured or unknown,
Edge does not submit a second usage stream. Empty/unknown observations never
erase your desired spool assignments.

#### SDCP: Elegoo Centauri Carbon and other SDCP printers

Printers on the open SDCP protocol connect by their address alone; there is no
password. Edge learns the printer's mainboard ID from the printer.

```yaml
- id: carbon
  name: Centauri Carbon
  adapter: sdcp
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the print state and the current job. With CANVAS on firmware 1.2
or later it also reports the four slots of each unit: whether filament is
loaded, the material and colour as the printer sees them, and which slot is
feeding; without CANVAS, the spool on the holder. Edge sends the printer read
requests only.

The printer counts no filament but keeps the file it printed. Once a print is
over, Edge reads that file from the printer and charges the spools what was
printed, marked as an estimate. So usage appears after a print, not during it. If
the file cannot be read within two hours, the print stays uncharged and the site
shows why.

#### Elegoo Centauri Carbon 2

The Centauri Carbon 2 speaks Elegoo's own MQTT interface, not SDCP. Edge needs
its address and the access code shown on the printer; leave `access_code` out if
the code was never changed.

```yaml
- id: carbon2
  name: Centauri Carbon 2
  adapter: elegoo_mqtt
  printer_url: 192.168.1.61
  access_code: ACCESS-CODE-FROM-PRINTER
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the print state, the current job and the CANVAS slots (without
CANVAS, the material of its single spool). Edge only reads the printer. Usage is
charged after a print by the file on the printer, as for SDCP printers.

#### Creality on stock firmware

Creality printers connect by their address alone; there is no password. Connect a
printer that runs Moonraker as `moonraker`.

```yaml
- id: k1c
  name: K1C
  adapter: creality
  printer_url: 192.168.1.62
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the print state, the current job and the CFS slots: the material,
colour and what is left, as the printer sees them. Edge only reads the printer.
The printer counts the filament it has used, and Edge charges that length to the
spool in the slot that feeds. If a print switched colour and back between two
readings, that stretch is charged to one spool.

#### Prusa over PrusaLink

Works with the MK4/MK4S, MK3.5, MK3.9, XL, CORE One, MINI and an MK3S with
Prusa-Link. Turn PrusaLink on at the printer: **Settings > Network > PrusaLink**.
The password is shown there. For an MK3S, enter the API key from the Prusa-Link
settings as `password`. `username` is needed only if you changed the user name.

```yaml
- id: mk4s
  name: MK4S
  adapter: prusalink
  printer_url: 192.168.1.63
  password: PASSWORD-FROM-PRINTER
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge reports the print state and the current job and, on a single-nozzle printer
without an MMU, the material. The printer does not report MMU3 slots or XL tools.
Edge only reads the printer. With a single spool, usage is charged after a print by
the file on the printer, plain or binary G-code. With an MMU or on an XL no spool is
charged: the printer does not say which one feeds.

### Update assignments without Orca

For Happy Hare 4.2 in **pull** mode, optionally enable `auto_refresh: true` on a
connection. First manually copy
[happy_hare_refresh.cfg](https://github.com/WeLizard/FilamentHub/blob/main/edge-agent/src/filamenthub_edge/templates/happy_hare_refresh.cfg)
into Klipper's config directory, include it after Happy Hare using
`[include happy_hare_refresh.cfg]`, and restart Klipper while idle. Both macro
sections are required. Review existing custom `MMU_GATE_MAP` wrappers for
compatibility first. Edge never installs the file or restarts printer software.
Then enable the option and restart the app.

The normal snapshot interval retrieves the latest website assignments. Only the
fixed guarded native refresh is permitted. Printing, pause and unknown state defer
application, including a late Moonraker callback. Cloud outage, revoked pairing,
foreign inventory key, changed hostname/printer, missing guard and non-pull mode
block updates. Edge never changes the mode. Logs and `--status` show `pending`,
`deferred`, `blocked`, `applied` and the reason; actual map verification acknowledges
success. Latest pending changes survive restart. Native Spoolman still owns usage;
remaining-weight changes alone never trigger refresh. Initial weight and registered
tag aliases are refreshed. Verify idle updates, print/pause deferral and recovery
on your own printer before relying on this feature.

### Update and recovery

Use the app's **Update** action when HA offers a new version; read the changelog
and include this app in a backup first. Schedule updates/backups while printers
are idle: a cold backup briefly stops Edge so the node and connection states are
captured together. HA allows up to 210 seconds for a graceful stop. Normal
restarts and container replacement preserve the local node ID, individual
credentials and pending events in `/data`. No new pairing is needed for an update.

Do not uninstall/reinstall to update, rename connection IDs or copy a backup to
a second concurrently running Edge. A restore is recovery of this node, not
provisioning another node. Protect HA backups: they include local credentials.
After restoring, verify each binding and pending queue before resuming prints.

- **Image cannot be downloaded:** check the exact app version was published as
  a public GHCR image for your architecture. Do not enter your FilamentHub login
  as registry credentials or use an unverified replacement image.
- **App starts but no printer appears:** an empty `connections` list is valid
  but connects nothing. Add an entry, save and restart; use the printer's LAN
  address, not `localhost` or the HA address.
- **PairingRequired / AuthenticationError:** generate a new code for that same
  printer in FilamentHub, replace only its code, save and restart. Preserve the ID.
- **ProviderUnavailable:** check the local endpoint and Moonraker authentication.
  Other connections continue; do not disable authentication to resolve the error.
- **ConfigurationError / StateError:** correct the reported configuration or
  restore a known-good app backup. Do not delete state files to force startup.

The app currently has no separate ingress dashboard or HA entities. Printer and
spool state is viewed in FilamentHub; app settings and logs are managed here.

## 中文

### 安装

需要带应用商店的 Home Assistant OS，并能通过局域网访问打印机。Home Assistant
Container 用户可将同一个 Edge 镜像作为独立 Docker 容器运行；本应用不通过 HACS 安装。

1. 打开 **设置 → 应用 → 安装应用 → 菜单 → 存储库**。
2. 添加 `https://github.com/WeLizard/filamenthub-edge-home-assistant`，找到 **FilamentHub Edge** 并安装。
   对应版本的公开镜像必须已发布；源代码不等于已发布的镜像。
3. 在 **配置** 中保留 FilamentHub 的 HTTPS 地址，添加打印机连接并保存。
   如果表单无法保存字段，请使用菜单中的 **YAML 编辑器**，随后在信息页启动应用。
4. 持续运行时开启 **开机启动**。检查 **日志**，并刷新 FilamentHub 打印机卡片：
   应收到实际槽位数据，而不仅是配对成功标记。

无需 SSH、入站端口、Supervisor API 权限或关闭保护。Edge 初始化本地存储后，
以非管理员身份运行。Moonraker 密钥保留在 HA 中。

### 连接打印机

每台打印机在 `connections` 中添加一条记录，无需重复安装应用。目前支持
Moonraker 配合 Happy Hare（`happy_hare`）或 Klipper 直送料（`legacy`）。
配置最多接受 32 个连接，实际承载能力取决于设备。

在 FilamentHub 的打印机供料系统设置中创建 Edge 配对码，填入对应连接及 Moonraker
的局域网地址和可选 API 密钥。上面的 YAML 示例展示了两个独立连接；请替换其中的
名称、地址和配对码。首次配对成功后，从 HA 配置中移除一次性配对码。
新配对码仅用于更新同一打印机的访问凭据。

修改配置后保存并重启。不要更改 `id`，它对应连接凭据、持久状态和待发送事件。
设置 `enabled: false` 仅暂停该连接。移除配置项不会删除已保存的数据；恢复相同
`id` 即可继续。某台打印机离线不会阻塞其他连接。

如果打印机同时连接了 OrcaSlicer 插件，两者都会统计用量，但只扣减一次，以 Edge
为主。Edge 超过六分钟没有上报时，网站从 Edge 中断处起采用插件的统计；Edge 恢复后
继续统计。

`/data` 保存连接状态及从 FilamentHub 获取的料盘分配。观测到空槽位或未知料盘
不会自动清除您指定的分配。Happy Hare 的料盘和分配交换使用 Moonraker 原生
Spoolman 集成；请先完成
[打印机设置](https://github.com/WeLizard/FilamentHub/tree/main/edge-agent#installation)。
已配置原生 Spoolman，或无法确认其状态时，Edge 不会发送第二份用量。
只有确认无原生 Spoolman、Happy Hare 的 Spoolman 支持关闭，且计数器与当前分配
料盘均明确时，才可独立上传用量。默认不发送打印机命令；不会写入 NFC/RFID。

#### 闪铸 Adventurer 5M / 5M Pro、AD5X、Creator 5 / 5 Pro

请在打印机网络设置中启用局域网模式，并记下其中显示的校验码以及设备信息中的序列号。
云模式会关闭本地 API，切回局域网模式后校验码可能改变。

```yaml
- id: creator5
  name: Creator 5 Pro
  adapter: flashforge
  printer_url: http://192.168.1.40
  serial_number: 打印机序列号
  check_code: 打印机校验码
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印机状态和当前任务。AD5X 和 Creator 5 上报耗材站的四个槽位：是否装有耗材，以及打印机上设置的材料和颜色；Adventurer 5M / 5M Pro 上报单卷耗材在打印机上设置的材料（需要 2.x 或更高版本固件）。

打印机不测量耗材用量，只上报切片软件对整个任务的估算。Edge 按打印进度折算，并从分配给当前供料槽位的料盘中扣减，同时标记为估算值。当前供料槽位不确定或没有估算时，不扣减。

#### Anycubic Kobra 3、Kobra S1、Kobra X

请在打印机屏幕上开启局域网模式。开启后打印机会与 Anycubic 云账号解绑，关闭该模式也不会恢复绑定。无需填写其他内容：打印机会自行提供其代理服务器的登录信息，Edge 每次读取时重新获取，且不会保存。

```yaml
- id: kobra-s1
  name: Kobra S1
  adapter: anycubic
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印机状态和当前任务；连接 ACE Pro 时还上报各单元的料槽：是否装有耗材、材料、颜色、剩余量以及当前供料槽位。运行 Rinkhals 固件的打印机请按 Klipper 打印机连接（`adapter: moonraker`）。

Edge 暂不扣减用量：打印机上报的任务数值含义尚未确认。此连接尚未在真实打印机上验证。

#### Bambu Lab

在打印机屏幕的网络设置中记下访问码和 IP 地址；序列号在设备信息中。无需开启“仅局域网”模式。

```yaml
- id: p1s
  name: P1S
  adapter: bambu
  printer_url: 192.168.1.50
  serial_number: 打印机序列号
  access_code: 打印机访问码
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 与打印机保持一条连接，上报打印机状态、当前任务，以及每个 AMS 槽位和外置料盘：是否装有耗材、材料、颜色、打印机测得的余量和 Bambu 料盘标签。Edge 每次连接只向打印机请求一次状态，不发送其他内容。在网站上设置槽位材料仍需通过 OrcaSlicer 插件。

打印机不测量耗材用量。Edge 从打印机读取当前任务的文件，取得切片软件对每种耗材的估算，按层或按打印进度折算，并从分配给任务所用槽位的料盘中扣减，同时标记为估算值。取消的任务只扣减已打印的部分。打印机上找不到与任务对应的文件时，带标签的 Bambu 料盘按打印机上报的余量统计，其他料盘不扣减。Edge 不统计启动之前或连接中断期间打印的部分。如果 OrcaSlicer 插件也在监视同一台打印机，网站会采用插件对这部分的统计，不会重复扣减。

Edge 会记住打印机首次接受访问码时出示的证书。之后如果有其他设备在该地址应答，Edge 不会向它发送访问码，并在日志中说明原因。更换打印机或主板后，请为该连接设置新的 `id`。

#### SDCP：Elegoo Centauri Carbon 及其他 SDCP 打印机

使用开放 SDCP 协议的打印机只需地址即可连接，无需密码。Edge 会从打印机读取主板 ID。

```yaml
- id: carbon
  name: Centauri Carbon
  adapter: sdcp
  printer_url: 192.168.1.60
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印状态和当前任务。在固件 1.2 或更高版本上连接 CANVAS 时，还会上报每个单元的四个料槽：是否装有耗材、打印机所见的材料和颜色，以及正在送料的料槽；未连接 CANVAS 时上报料架上的料卷。Edge 只向打印机发送读取请求。打印机不统计耗材用量，因此不会扣减料卷。

#### Elegoo Centauri Carbon 2

Centauri Carbon 2 使用 Elegoo 自己的 MQTT 接口，而不是 SDCP。Edge 需要它的地址和打印机屏幕上显示的访问码；如果从未修改过访问码，可以省略 `access_code`。

```yaml
- id: carbon2
  name: Centauri Carbon 2
  adapter: elegoo_mqtt
  printer_url: 192.168.1.61
  access_code: 打印机访问码
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印状态、当前任务和 CANVAS 料槽（未连接 CANVAS 时上报单卷的材料）。Edge 只读取打印机。打印机不统计耗材用量，因此不会扣减料卷。

#### 使用原厂固件的 Creality

Creality 打印机只需地址即可连接，无需密码。运行 Moonraker 的打印机请使用 `moonraker`。

```yaml
- id: k1c
  name: K1C
  adapter: creality
  printer_url: 192.168.1.62
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印状态、当前任务和 CFS 料槽：打印机所见的材料、颜色和剩余量。Edge 只读取打印机。打印机自己统计已用耗材的长度，Edge 按此长度从正在送料的料槽的料卷中扣减。如果打印在两次读取之间切换颜色后又切换回来，这一段会计入同一料卷。

#### 通过 PrusaLink 连接 Prusa

适用于 MK4/MK4S、MK3.5、MK3.9、XL、CORE One、MINI 以及使用 Prusa-Link 的 MK3S。在打印机上启用 PrusaLink：**Settings → Network → PrusaLink**，密码也显示在那里。MK3S 请在 `password` 中填写 Prusa-Link 设置中的 API 密钥。只有修改过用户名时才需要 `username`。

```yaml
- id: mk4s
  name: MK4S
  adapter: prusalink
  printer_url: 192.168.1.63
  password: 打印机密码
  pairing_code: FH-ZZZZZ-ZZZZZ
```

Edge 上报打印状态和当前任务；单喷嘴且无 MMU 的打印机还会上报材料。打印机不报告 MMU3 料槽和 XL 工具头。Edge 只读取打印机。打印机不统计耗材用量，因此不会扣减料卷。

### 无需 Orca 更新分配

Happy Hare 4.2 的 **pull** 模式可在连接中启用 `auto_refresh: true`。先手动将
[happy_hare_refresh.cfg](https://github.com/WeLizard/FilamentHub/blob/main/edge-agent/src/filamenthub_edge/templates/happy_hare_refresh.cfg)
复制到 Klipper 配置目录，在 Happy Hare 之后添加 `[include happy_hare_refresh.cfg]`，
并在打印机空闲时重启 Klipper。必须保留两个宏；现有自定义 `MMU_GATE_MAP` 包装需先检查
兼容性。Edge 不安装配置、不重启打印机。然后启用选项并重启应用。

正常同步间隔获取网站最新分配，只允许固定的受保护原生刷新。打印、暂停或状态未知时延迟
应用，包含 Moonraker 的异步回调。云端离线、配对撤销、料盘密钥不匹配、hostname/打印机
变化、保护配置缺失或非 pull 模式都会阻止更新；不会自动切换模式。日志和 `--status` 显示
`pending`、`deferred`、`blocked`、`applied` 及原因。必须验证实际槽位映射后才确认成功，
待处理最新分配在重启后保留。原生 Spoolman 继续负责用量，剩余重量变化不触发刷新；
初始重量和已注册标签属于刷新属性。请在自己的打印机上验证空闲更新、打印/暂停时等待及恢复。

### 更新与恢复

HA 提供新版本时，先阅读更新说明并备份本应用，再使用 **更新**。请在打印机空闲时
更新和备份：冷备份会短暂停止 Edge，正常停止最多等待 210 秒。重启或替换容器会保留
`/data` 中的节点和连接标识、凭据及待发送事件，无需再次配对。

不要通过卸载重装来更新，也不要在另一台同时运行的 Edge 上使用同一备份。恢复备份
是恢复原节点，而不是建立新节点。备份含本地密钥，请妥善保管，并在恢复后检查连接
和事件队列，再恢复打印。

- **镜像无法下载：** 确认 GHCR 中已发布适配当前架构的准确版本。不要将 FilamentHub
  登录密码用作镜像仓库凭据，也不要替换为未经验证的镜像。
- **应用运行但没有打印机：** 检查 `connections` 是否为空，保存后重启。使用打印机
  的局域网地址，而非 `localhost` 或 HA 地址。
- **PairingRequired / AuthenticationError：** 为同一打印机创建新配对码，仅替换配对码，
  保存并重启；保留原 `id`。
- **ProviderUnavailable：** 检查 Moonraker 地址及密钥，不要关闭身份验证。其他连接仍可运行。
- **ConfigurationError / StateError：** 修正报错的配置或恢复有效备份，不要删除状态文件强行启动。

打印机与料盘在 FilamentHub 网站查看；本应用提供配置与日志，尚不提供 HA 实体或内嵌控制面板。
