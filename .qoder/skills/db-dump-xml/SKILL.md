---
name: db-dump-xml
description: Выгрузка конфигурации 1С в XML-файлы. Используй когда нужно выгрузить конфигурацию в файлы, XML, исходники, DumpConfigToFiles
argument-hint: "[database] [outputDir]"
allowed-tools:
  - Bash
  - Read
  - Glob
  - AskUserQuestion
---

# /db-dump-xml — Выгрузка конфигурации в XML

Выгружает конфигурацию информационной базы в XML-файлы (исходники). Поддерживает полную, инкрементальную, частичную выгрузку и обновление ConfigDumpInfo.

## Usage

```
/db-dump-xml [database] [outputDir]
/db-dump-xml dev src/config
/db-dump-xml dev src/config -Mode Full
/db-dump-xml dev src/config -Mode Partial -Objects "Справочник.Номенклатура,Документ.Заказ"
```

## Параметры подключения

Прочитай `.v8-project.json` из корня проекта и разреши базу:
1. Если пользователь указал параметры подключения (путь, сервер) — используй напрямую
2. Если указал базу по имени — ищи по id / alias / name в `.v8-project.json`
3. Если не указал — сопоставь текущую ветку Git с `databases[].branches`
4. Если ветка не совпала — используй `default`
Платформа — `v8path` найденной записи базы, иначе корневой `v8path`. Не задан ни там, ни там — `-V8Path` не передавай.
Если файла нет — предложи `/db-list add`.
Если использованная база не зарегистрирована — после выполнения предложи добавить через `/db-list add`.
Если в записи базы указан `configSrc` — используй как каталог выгрузки по умолчанию.
Для `-Extension` каталог берётся из `extensions[].src` записи базы, если он там указан.

## Команда

```powershell
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" <параметры>
```

### Параметры скрипта

| Параметр | Обязательный | Описание |
|----------|:------------:|----------|
| `-V8Path <путь>` | нет | Каталог bin платформы, или полный путь к `1cv8.exe` / `ibcmd.exe` |
| `-InfoBasePath <путь>` | * | Файловая база |
| `-InfoBaseServer <сервер>` | * | Сервер 1С (для серверной базы) |
| `-InfoBaseRef <имя>` | * | Имя базы на сервере |
| `-UserName <имя>` | нет | Имя пользователя |
| `-Password <пароль>` | нет | Пароль |
| `-Dbms <вид>` | нет | Вид СУБД серверной базы: `MSSQLServer` / `PostgreSQL` / `IBMDB2` / `OracleDatabase` |
| `-DbServer <сервер>` | нет | Сервер СУБД |
| `-DbName <имя>` | нет | Имя базы в СУБД |
| `-DbUser <имя>` | нет | Пользователь СУБД |
| `-DbPassword <пароль>` | нет | Пароль пользователя СУБД |
| `-ConfigDir <путь>` | да | Каталог для выгрузки |
| `-Mode <режим>` | нет | `Full` / `Changes` (по умолч.) / `Partial` / `UpdateInfo` |
| `-Objects <список>` | для Partial | Имена объектов через запятую |
| `-Extension <имя>` | нет | Выгрузить расширение |
| `-AllExtensions` | нет | Выгрузить все расширения |
| `-Format <формат>` | нет | `Hierarchical` (по умолч.) / `Plain` |
| `-AdditionalV8Arguments <список>` | нет | Доп. аргументы запуска `1cv8.exe` через запятую, напр. `/UseHwLicenses+` |
| `-AdditionalIbcmdArguments <список>` | нет | Доп. аргументы `ibcmd` через запятую, в форме `--ключ=значение` |

> `*` — нужен либо `-InfoBasePath`, либо пара `-InfoBaseServer` + `-InfoBaseRef`

Реквизиты СУБД (`-Db*`) нужны только `ibcmd`: у него нет адреса кластера, и к серверной базе он
подключается напрямую к СУБД. Конфигуратор берёт серверную базу из пары `-InfoBaseServer` +
`-InfoBaseRef`, поэтому при движке `1cv8` и при файловой базе навык на эти параметры отказывает.
В реестре баз реквизиты лежат в блоке `databases[].dbms` (`kind` / `server` / `name` / `user` /
`password`) — явные параметры сильнее реестра. `-UserName`/`-Password` — вход в саму ИБ,
`-DbUser`/`-DbPassword` — вход в СУБД; это разные учётные записи.
Без `-UserName` `ibcmd` не выполняет команду, а требует вход в ИБ у консоли (закрытый stdin его
не останавливает): навык прерывает такой запуск через 10 с.

### Режимы выгрузки

| Режим | Описание |
|-------|----------|
| `Full` | Полная выгрузка — все объекты конфигурации. Пишет поверх каталога: файлы, которых нет в конфигурации, остаются |
| `Changes` | Инкрементальная — только изменённые с последней выгрузки (по `ConfigDumpInfo.xml`). Если выгрузки в каталоге ещё нет (пусто или только `.git`, README), выгружает полностью |
| `Partial` | Частичная — выбранные объекты из параметра `-Objects` |
| `UpdateInfo` | Обновить только ConfigDumpInfo.xml без выгрузки файлов |

> Если пользователь просит выгрузить конкретные объекты — используй `-Mode Partial` с `-Objects`.

`Changes` отказывает, если в каталоге есть выгрузка без `ConfigDumpInfo.xml` или каталог выгружен
в другой версии формата (другой платформой). `-Mode Full` в таком случае перевыгрузит всё дерево,
и изменятся все файлы, поэтому решение о полной выгрузке оставь пользователю.

**`Changes` + `-AllExtensions` требует `ConfigDumpInfo.xml` в КОРНЕ каталога** («Не удалось найти
файл версий»). Дерево расширений, снятое тем же `-AllExtensions`, корневой файл версий не получает
(он пишется только при выгрузке конфигурации) — корневой `Changes` для расширений поэтому не
работает, только `-Mode Full`. Сама выгрузка расширений полна и недорога: это нормальный путь
обновить их содержимое.

**Пустые `user`/`password` в реестре баз** дают «Пользователь ИБ не идентифицирован» на
`1cv8.exe` — секреты в `.v8-project.json` не хранятся, передавай `-UserName`/`-Password`
явно (например, из `HKCU\Environment`: `V8_DB_USER`, `V8_DB_PASS`).

**База занята Конфигуратором** — `1cv8.exe` берёт монопольный доступ и падает «Ошибка блокировки
информационной базы для конфигурирования». Закрывать чужой сеанс не обязательно: переключись на
`ibcmd`, он монопольного доступа не требует. Движок выбирается `-V8Path` на `ibcmd.exe`; тогда
и только тогда передаются реквизиты СУБД (`-Dbms`/`-DbServer`/`-DbName`/`-DbUser`/`-DbPassword`) —
с движком 1cv8 эти же параметры отвергаются «used by ibcmd only». Выгрузка расширений через ibcmd
тоже возможна и держит `-Mode Full` (см. про корневой `ConfigDumpInfo` выше). Проверено на
8.5.1.1529: серверная база, открытый Конфигуратор — ibcmd-выгрузка прошла при живом сеансе.

## Примеры

```powershell
# Полная выгрузка (файловая база)
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -V8Path "C:\Program Files\1cv8\8.3.25.1257\bin" -InfoBasePath "C:\Bases\MyDB" -UserName "Admin" -ConfigDir "C:\WS\cfsrc" -Mode Full

# Серверная база через ibcmd: вместо адреса кластера — прямые реквизиты СУБД
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -V8Path "C:\Program Files\1cv8\8.5.1.1529\bin\ibcmd.exe" -InfoBaseServer "srv01" -InfoBaseRef "MyApp_Dev" -UserName "Admin" -Password "secret" -Dbms MSSQLServer -DbServer "db01" -DbName "MyApp_Dev" -DbUser sa -DbPassword "…" -ConfigDir "C:\WS\cfsrc" -Mode Full

# Инкрементальная выгрузка
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -InfoBasePath "C:\Bases\MyDB" -UserName "Admin" -ConfigDir "C:\WS\cfsrc" -Mode Changes

# Частичная выгрузка
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -InfoBasePath "C:\Bases\MyDB" -UserName "Admin" -ConfigDir "C:\WS\cfsrc" -Mode Partial -Objects "Справочник.Номенклатура,Документ.Заказ"

# Серверная база
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -InfoBaseServer "srv01" -InfoBaseRef "MyApp_Dev" -UserName "Admin" -Password "secret" -ConfigDir "C:\WS\cfsrc" -Mode Full

# Выгрузка расширения
powershell.exe -NoProfile -File ".qoder/skills/db-dump-xml/scripts/db-dump-xml.ps1" -InfoBasePath "C:\Bases\MyDB" -UserName "Admin" -ConfigDir "C:\WS\ext_src" -Mode Full -Extension "МоёРасширение"
```

## Точечная выгрузка для сверки свойств

Объект из базы можно вытянуть по имени без полного дампа — `-Mode Partial -Objects
"ОбщийМодуль.Х,Документ.У"`. Так проверяют то, что важнее текста: флаги общего модуля
(`Server`/`ExternalConnection`/`ServerCall`/`Privileged`), состав ТЧ, права. Копия чужой выгрузки тут
не годится: у неё свои версии, а база после правок — своя. Выгруженный `ConfigDumpInfo.xml`
попутно даёт реальные `configVersion` модулей для точек отладки.
