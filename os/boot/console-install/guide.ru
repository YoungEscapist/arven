Выполняйте команды по одной. Для установки не нужен интернет.
Используйте пустой диск ВМ. В примере это /dev/vda. Проверьте имя и размер.

  arven-install disks                 Список дисков и их размер
  cat /run/install.rune               Посмотреть настройки системы
  vi /run/install.rune                По желанию изменить файл. Для сохранения Esc и :wq
  arven-install check                 Проверить Rune и выбор пакетов
  arven-install passwd demo           Задать имя и пароль для входа (от 10 байт)
  arven-install partition /dev/vda    Проверить диск и подтвердить запись GPT
  arven-install encrypt               Задать отдельную фразу LUKS2 (16-128 знаков ASCII)
  arven-install mkfs                  Создать ext4 внутри открытого тома
  arven-install mount                 Смонтировать данные в /state
  arven-install configure             Сохранить и проверить пользователя и настройки
  arven-install boot                  Закрыть LUKS2 и записать загрузчик UEFI
  off                                 Выключить ВМ и извлечь ISO

Команда arven-install status подскажет следующий шаг. Раздел EFI не зашифрован.
После перезапуска разблокируйте диск и войдите. Для справки введите commands.
