<p align="center">
  <a href="artwork/arven-ribbon.svg">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="artwork/arven-ribbon-badge.png">
      <img src="artwork/arven-ribbon.png" alt="Логотип Arven Linux" width="144" height="144">
    </picture>
  </a>
</p>

<h1 align="center">Arven Linux</h1>

[English](README.md) · [A New Chapter](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) · [Проверка подписи](release/VERIFY.md) · [Установка и резервная копия](os/docs/results/workstation-7.4/system-arven.ru.md) · [Исходники](release/SOURCES.md)

Arven Linux — самостоятельный дистрибутив. В [конфигурации Rune](os/configs/console/arven.rune) задаются имя компьютера, режим входа, оболочка, команды, пакеты и правила доступа. Rune заранее составляет план служб. При загрузке **ninit** получает PID 1 и запускает службы в нужном порядке.

**Первая альфа 0.1.0-alpha.1 предназначена для отдельной ВМ x86‑64 с UEFI.** Установщик перезаписывает выбранный диск. Используйте тестовые пароли. Оставьте физические диски и домашние каталоги хоста отключёнными.

## Запуск

Скачайте из [Releases](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) архив `Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz`, `SHA256SUMS` и `SHA256SUMS.sig`. [Проверьте подпись и хеш](release/VERIFY.md). В архиве уже есть образ и прошивка OVMF. Потребуются Linux, Python 3.11+ и QEMU для x86‑64 с GTK. Запускайте от обычного пользователя.

~~~sh
tar xzf Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz
cd Arven-Linux-0.1.0-alpha.1-x86_64
sha256sum -c SHA256SUMS
python3 -I run.pyz --check
python3 -I run.pyz --vm arven
~~~

Если KVM недоступен, добавьте `--tcg`. После загрузки откроется командная строка Brush. Введите `guide ru` для пошаговой установки или `guide en` для справки на английском. После установки программа сама отключит ISO и загрузит ВМ. Команда `desktop` открывает IWC, Super+Enter — терминал Foot, F12 возвращает в консоль. Команда `off` завершает работу с сохранением. При следующем запуске укажите то же имя ВМ. Для сети добавьте `--network`.

Для собственной ВМ доступен отдельный ISO. В [инструкции](os/docs/results/workstation-7.4/system-arven.ru.md) описаны установка, проверка системы и перенос ВМ.

## Ручная установка

Начните с `arven-install disks` и `cat /run/install.rune`. Чтобы изменить имя компьютера, часовой пояс, режим сеанса или список программ, откройте `vi /run/install.rune` и выполните `arven-install check`. [Образец настроек](os/configs/console/install.rune) использует тот же язык Rune, что и основной проект системы. В [справочнике настроек](os/docs/manual-settings.ru.md) есть пример файла, список пакетов и команды для проверки после входа.

Установка идёт по отдельным командам. Команда `arven-install status` показывает следующий шаг. Сверьте имя пустого диска в ВМ перед разметкой. [Полный гайд](os/docs/results/workstation-7.4/system-arven.ru.md) содержит подтверждение GPT, шифрование, создание ext4, настройку учётной записи и установку загрузчика.

![Встроенный гайд в консоли Brush](os/docs/results/workstation-7.4/system-arven/welcome.png)

## Первые команды в ВМ

~~~sh
arven system doctor --ru
arv available
arv list
arv verify
arven system source
rune check /etc/arven/system.rune
arven system save --installed example
arven system plan --installed example/system.rune
~~~

Проект образа `/etc/arven/system.rune` доступен для чтения. В своей копии можно сравнивать настройки с установленными. Команды `arven edit`, `arven plan`, `arven apply` и `arven rollback` работают с личным профилем. Краткая справка открывается командой `commands`.

## Что входит в альфу

- [Система](os/) с Linux 7.4.0, KernShuffle, Brush 0.5.0 и 90 командами uutils. Системные скрипты и аварийный сеанс используют BusyBox ash.
- [ninit и Rune](ninit/) для управления службами и проверки конфигурации.
- [arv](arv/) для проверки подписанного каталога и переключения поколений пакетов. Поиск в снимке Nixpkgs охватывает больше программ, чем доступно для установки с образа.
- [doas-rs](os/access/) сверяет решения Rust и Rattle. В альфе он только показывает результат проверки. Запуск команд с повышенными правами отключён.
- Раздел данных защищён LUKS2. Загрузочный раздел EFI открыт.

## Fastfetch в ветке main

В новых сборках `fastfetch` доступен в Live-среде и после установки. В опубликованной альфе его ещё нет. Чтобы посмотреть [логотип Arven](os/configs/fastfetch/) на компьютере с Fastfetch, выполните команду из корня репозитория. Личный конфиг останется без изменений.

~~~sh
fastfetch --config "$PWD/os/configs/fastfetch/config.jsonc" --logo "$PWD/os/configs/fastfetch/arven.txt"
~~~

## Разработка

Для сборки инструментов нужны x86‑64 Linux, свежая стабильная версия Rust с Cargo, компилятор C, GNU Make, Python 3.11+ и библиотеки разработки libsodium и zstd. Зависимости Cargo из сети не скачиваются.

~~~sh
make tools
./build/rune check os/configs/console/arven.rune
./build/arv --help
make check
~~~

Для [сборки ISO](release/BUILD.md) нужны дополнительные входные файлы. Команда `make -C os check-brush-inputs check-fastfetch-inputs` проверяет файлы Brush и Fastfetch перед сборкой. В репозитории сохранены история компонентов, старые лабораторные сценарии и совместимость с командами `nit`, `nith` и `nixith`. Альфа распространяется в виде фиксированного образа. Каналы непрерывных обновлений и переход между выпусками пока в планах.
