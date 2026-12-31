# Подготовка сборки ARM64 через nit

Для [запуска готовой системы](arm64.ru.md) подготовка инструментов не нужна. Здесь показано, как на хосте Linux x86-64 собрать четыре программы для гостя ARM64 и образ консольной ВМ.

В [списке входов](../kernel/arm64-inputs.json) зафиксированы пути и хеши двенадцати объектов из кэша Nixpkgs. Среди них кросс-компоновщик GNU для хоста, стандартная библиотека Rust 1.99.1 для гостя, статический BusyBox, glibc и её заголовки, libgcc, libsodium и libzstd. Четыре хостовых объекта поставляют загрузчик и библиотеки x86-64 для GNU binutils. Они хранятся в `host-lib`. Гостю предназначены библиотеки AArch64 из `lib`. Заголовки ядра поставляются отдельно с Linux 7.4.0.

## Обновление клиентских программ

Если PID 1 уже собран и менялись только инструменты командной строки, `make arm64-live` соберёт `nith`, `nit` и обычную и экспортную версии `nixith` в новом каталоге `build/arm-live`. По умолчанию используется доверенный `build/arm-programs/ninit`. Задайте `ARM64_PROGRAMS`, если проверенный PID 1 находится в другом каталоге. Сборщик проверяет формат ELF, интерпретатор и путь к библиотекам перед использованием этого файла.

Новый каталог автоматически подхватывают временные `./preview arm64 --rebuild`, `--nixpkgs`, `--config` и `--export`. При последующем обновлении выберите новое имя через `ARM64_LIVE` и укажите полный путь через `NIXITH_ARM_PROGRAMS` при запуске. Для проверки одного клиента есть `python3 tools/arm64_programs.py --only nith --output НОВЫЙ_КАТАЛОГ` и `--only nit`. Готовые образы и старые поколения сохраняются.

## Локальная сборка

Выполняйте в Bash от обычного пользователя из корня проекта. На этой машине есть [среда сборки](../README.md#собрать-с-нуля), подготовленные хостовые программы, исходные проекты, архивы и QEMU. Команды создают новые каталоги и используют готовую копию ядра и его заголовков.

~~~bash
source build/local-env.sh
make nit-build-cache
make arm64-toolchain ARM64_TOOLS=build/my-tools
cp -a build/arm-toolchain/kernel build/my-tools/kernel
make arm64-programs ARM64_TOOLS=build/my-tools ARM64_PROGRAMS=build/my-programs
make arm64 ARM64_TOOLS=build/my-tools ARM64_PROGRAMS=build/my-programs ARM64=build/my-arm
export QEMU_AARCH64="$PWD/build/arm-toolchain/qemu/qemu-system-aarch64"
make check-arm64 ARM64_TOOLS=build/my-tools ARM64=build/my-arm
NIXITH_ARM64=build/my-arm ./preview arm64
~~~

Для новой [сборки ядра](../kernel/README.ru.md#arm64-для-qemu-virt) замените шаг `cp` на команду ниже. Понадобятся Clang, утилиты Kbuild и проверяемый архив Linux 7.4.0. Подоболочка ограничивает действие переменных Kbuild.

~~~bash
(
  source build/linux74/env.sh
  python3 kernel/arm64.py --source build/linux74/linux-7.4.tar.xz \
    --toolchain build/my-tools --output build/my-tools/kernel --jobs 5
)
~~~

## Сборка для экспорта

Понадобится дополнительное [ядро с драйверами virtio](../kernel/README.ru.md#дополнительный-порт-для-экспорта-проекта) в `kernel-export` рядом с обычным `kernel`. Комплект на стенде уже собран. В `build/arm-toolchain/kernel-export` есть локальная ссылка на результат в `build/arm-tools-standalone/kernel-export`. `preview arm64 --export` ищет отдельный комплект программ в `build/arm-programs-export`. Для своего набора выполните из Bash

~~~bash
source build/local-env.sh
make arm64-export-programs ARM64_TOOLS=build/arm-tools-standalone ARM64_EXPORT_PROGRAMS=build/my-export-programs
export QEMU_AARCH64="$PWD/build/arm-toolchain/qemu/qemu-system-aarch64"
make check-arm64-export ARM64_TOOLS=build/arm-tools-standalone ARM64_EXPORT_PROGRAMS=build/my-export-programs
NIXITH_ARM_TOOLS=build/arm-tools-standalone NIXITH_ARM_PROGRAMS=build/my-export-programs \
  ./preview arm64 --export ~/arm-report
~~~

В этом наборе `nixith` и `nixith-export` собраны отдельно. Только запрос `--export` добавляет в гостя второй вариант в качестве `/bin/nixith` и подключает порт. В обычных образах, сохранённых поколениях и переносимых файлах порта нет. [Сквозной тест](../tests/vm_arm64_export.py) проверяет передачу, содержимое и права семи файлов, повторную загрузку и выключение без отправки.

## Что делает nit

`make nit-build-cache` собирает отдельный хостовый `nit` с командами `cache info` и `cache unpack`. В госте остаётся клиент со встроенным режимом `offline-profile`. [Подготовка инструментов](../tools/arm64_toolchain.py) вызывает `nit` дважды на объект. Сначала проверяются подпись, путь, хеш NAR и формат записи. Архив ищется по пути, вычисленному из закреплённого хеша. Затем `nit` проверяет размеры и SHA-256 сжатого файла и распакованного потока, извлекает объект во временный каталог. Подпись кэша относится к NAR и его ссылкам. Размер и хеш сжатого файла в неё не входят.

Основной кэш расположен в `build/arm-inputs/{metadata,nar}`. Для другого каталога укажите `ARM64_INPUTS` в команде `make`. Доступны также общие каталоги `NIT_METADATA_CACHE` и `ARCHIVES`, а для метаданных — `../nit-next/tests/fixtures/ripgrep`. Если локально чего-то не хватает, обычная команда завершится с указанием файла. Для сетевой загрузки недостающих входов выполните `make fetch-arm64-toolchain ARM64_TOOLS=build/my-tools` вместо `make arm64-toolchain`. Загрузка через `curl` использует `cache.nixos.org`. Кэш пополняется после успешной проверки каждой пары файлов. Повреждённые или конфликтующие записи вызывают ошибку. Для пакетов самой системы есть отдельная команда `make fetch-arm64`.

На стенде трассировка подготовки показала 24 вызова `nit` и ни одного подключения. Сборка гостевых программ и образа из этих входов не запускала клиент Nix и не подключалась к сети. Для сборки Linux и программ [обёртки binutils](../tools/arm64_programs.py) запускают локальный загрузчик с библиотеками из `binutils/lib` и `host-lib`. На этом компьютере готовый набор находится в `build/arm-tools-standalone`. В прежнем `build/arm-toolchain` сохранён запуск с зависимостями хоста.

Остальные инструменты хоста требуют подходящего окружения. Нужны совместимый `rustc`, `clang`, `cc`, `patchelf` и системные библиотеки. На этом стенде часть этих программ находится в `/nix/store`. Двенадцать архивов не включают компилятор хоста, ядро или QEMU.

## Проверка

Для проверки binutils без хостовых библиотек выполните `make check-arm64-binutils ARM64_TOOLS=build/arm-tools-standalone`. Укажите свой каталог после `ARM64_TOOLS=`, если подготовили новый набор. Нужны `bwrap`, `file` и статический BusyBox для x86-64 в переменной `BUSYBOX`. [Тест](../tests/arm64_binutils.py) запускает все 18 инструментов без `/nix`, `/lib` и `/usr`. Ассемблер и компоновщик создают исполняемый ELF с функцией AArch64. Команды `readelf` и `objdump` сверяют тип и инструкции без исполнения полученной программы.

`make check-arm64-toolchain` проверяет отказы при отсутствии архивов, повреждении данных и существующем каталоге результата. Три теста используют локальный `arm-libgcc` и настоящий `nit` с имитацией транспорта. При отсутствии этих файлов они пропускаются. Сеть не нужна. `make check-arm64` проверяет собранный образ, загрузку в QEMU, применение и откат второго профиля, а также отказ при порче архива.
