# Консоль с micro и fzf

Этот пример запускается от `demo` с UID 1000. Linux 7.4.0 и `ninit` загружаются в изолированной ВМ без сети и диска. Доступны десять программ из Nixpkgs и базовые команды BusyBox. Внешний файл [terminal.nith](../configs/user/terminal.nith) выбирает программы и запускает службу `report`. Внутри ВМ она пишет версию редактора в `/home/demo/report.log`.

## Первый запуск

Из корня репозитория выполните

~~~sh
./preview user --archive build/nixith-terminal-7.4.pyz --boot-profile configs/user/terminal.nith
~~~

Флаг `--boot-profile` применяет указанный доверенный файл при входе. Чтобы сначала просмотреть изменения, замените его на `--config` и выполните `nixith plan` и `nixith apply` в госте. Добавьте `--system aarch64-linux` для запуска ARM64 на x86-64. Первая загрузка под эмуляцией занимает больше времени.

В консоли `nixith>` выполните

~~~sh
cat report.log
nit list
micro notes.txt
~~~

Наберите текст. Нажмите Ctrl+S, затем Ctrl+Q. Вернувшись в оболочку, выполните

~~~sh
cat notes.txt
fd --type f | fzf --filter=notes
file -Lb "$(which micro)"
hyperfine --version
nit verify
nixith rollback
cat notes.txt
off
~~~

Откат возвращает прежние программы и службы. Введённый текст остаётся в домашнем каталоге до выключения. Для переноса используйте отдельный запуск с `--home`.

## Сохранение и перенос

Для нового хранилища выберите свободное имя в своём домашнем каталоге. В первом запуске на хосте выполните

~~~sh
./preview user --archive build/nixith-terminal-7.4.pyz --home ~/nixith-notes --config configs/user/terminal.nith
~~~

В госте выполните `nixith plan`, `nixith apply`, затем `micro notes.txt`. Сохраните файл, выйдите из редактора и выполните `home save` и `off`. Снимок публикуется на хосте при штатном завершении ВМ. Проверить номера сохранений можно командой `./preview user --home ~/nixith-notes --history`.

Если это первое сохранение и файл `profile.nith` не менялся, на хосте выполните

~~~sh
./preview user --archive build/nixith-terminal-7.4.pyz --system aarch64-linux --home ~/nixith-notes --restore 1 --resume-profile configs/user/terminal.nith
~~~

Внутри выполните `cat notes.txt` и `file -Lb "$(which micro)"`. В новом госте работает редактор для ARM64. Для автоматического применения нужны и доверенное хранилище, и точное совпадение сохранённого черновика с файлом на хосте. Без `--resume-profile` программы можно проверить и применить вручную. [Как устроены снимки](home.ru.md).

## Кто управляет процессами

~~~sh
busybox pstree -p 1
busybox ps -o pid,ppid,user,comm
svc snapshot
~~~

`PID` обозначает процесс, `PPID` — его родителя. Системный `ninit` с PID 1 запускает пользовательский `ninit` и оболочку. Пользовательский менеджер запускает `worker`. У `report` есть процесс только во время выполнения команды. В третьем столбце `svc snapshot` PID 0 у уже выполненной службы или цели означает отсутствие работающего процесса. В оболочке `echo $$` покажет её собственный PID.

## Состав и проверка

В набор входят `fd`, `file`, `fzf`, `hello`, `hyperfine`, `jq`, `micro`, `ripgrep`, `tree` и `which`. В поиске `nit discover` доступны 28 835 имён кандидатов. Установка других программ требует подготовки архива на хосте. [Как посмотреть размер загрузки](catalog.ru.md#оценить-загрузку-до-сборки).

Готовый `build/nixith-terminal-7.4.pyz` занимает 99 494 148 байт. SHA-256 этой сборки — `c77af29dbdc63de6077fd492e1284c1a11135589163463bddfbebd3dbbd947c6`. Личные слои занимают 49,87 МиБ на x86-64 и 51,36 МиБ на ARM64. Лимит каждого слоя равен 64 МиБ. На другой Linux-машине с Python 3.11+ и QEMU скопируйте рядом доверенные архив и `terminal.nith`. Сверьте хеш архива по доверенному каналу и прочитайте конфиг перед запуском. Архив содержит исполняемый код.

~~~sh
sha256sum nixith-terminal-7.4.pyz
python3 -I nixith-terminal-7.4.pyz --check
python3 -I nixith-terminal-7.4.pyz --boot-profile terminal.nith
~~~

Для разработчика с [подготовленными клиентами и пакетами](profile-packages.ru.md) команда `make terminal-demo TERMINAL_DEMO=build/my-terminal.pyz` собирает новый архив из локального кэша. Если программ ещё нет, воспользуйтесь `./nixith-vm profile build/my-terminal.pyz --config configs/user/terminal.nith --nixpkgs --fetch`. Сборщик сохраняет только имена выбранных программ. Отдельно передайте ваш файл при загрузке. Команда `make check-terminal TERMINAL_DEMO=build/my-terminal.pyz` проверяет обе платформы, ввод кириллицы в редакторе, откат, перенос заметки и выход.
