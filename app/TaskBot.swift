// Командный центр TaskBot в строке меню macOS: вкл/выкл бота, статус, открытые задачи.
import AppKit
import ServiceManagement
import SQLite3
import SwiftUI

let home = FileManager.default.homeDirectoryForCurrentUser.path
let projectPath = Bundle.main.object(forInfoDictionaryKey: "TaskBotProjectPath") as? String ?? ""
let taskbotPath = projectPath + "/bin/taskbot"
let dataPath = Bundle.main.object(forInfoDictionaryKey: "TaskBotDataPath") as? String
    ?? home + "/Library/Application Support/TaskBot"
let dbPath = dataPath + "/tg-inbox.db"
let logPath = Bundle.main.object(forInfoDictionaryKey: "TaskBotLogPath") as? String
    ?? home + "/Library/Logs/TaskBot/tg-inbox.log"
let cardURLTemplate = Bundle.main.object(forInfoDictionaryKey: "TaskBotCardURL") as? String
let botURL = (Bundle.main.object(forInfoDictionaryKey: "TaskBotUsername") as? String).flatMap {
    URL(string: "tg://resolve?domain=" + $0)
}
let botLabel = Bundle.main.object(forInfoDictionaryKey: "TaskBotLaunchdLabel") as? String ?? "local.taskbot.bot"
let launchdLabel = "gui/\(getuid())/\(botLabel)"

struct BotTask: Identifiable {
    let id: Int
    let title: String
    let due: String
    let cardKey: String?
}

@discardableResult
func run(_ path: String, _ args: [String]) -> Int32 {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    p.standardOutput = FileHandle.nullDevice
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return -1 }
    p.waitUntilExit()
    return p.terminationStatus
}

func firstCardKey(_ text: String) -> String? {
    guard let re = try? NSRegularExpression(pattern: "\\b[A-Z][A-Z0-9]{1,15}-\\d+\\b"),
          let m = re.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
          let r = Range(m.range, in: text) else { return nil }
    return String(text[r])
}

func loadTasks() -> [BotTask] {
    var db: OpaquePointer?
    guard sqlite3_open_v2(dbPath, &db, SQLITE_OPEN_READONLY, nil) == SQLITE_OK else { return [] }
    defer { sqlite3_close(db) }
    var stmt: OpaquePointer?
    let sql = "SELECT id, title, due, details FROM tasks WHERE status = 'open' ORDER BY id"
    guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return [] }
    defer { sqlite3_finalize(stmt) }
    var out: [BotTask] = []
    while sqlite3_step(stmt) == SQLITE_ROW {
        let col = { (i: Int32) in sqlite3_column_text(stmt, i).map { String(cString: $0) } ?? "" }
        let title = col(1)
        out.append(BotTask(id: Int(sqlite3_column_int(stmt, 0)), title: title, due: col(2),
                           cardKey: firstCardKey(title + "\n" + col(3))))
    }
    return out
}

func markDone(_ id: Int) {
    var db: OpaquePointer?
    guard sqlite3_open_v2(dbPath, &db, SQLITE_OPEN_READWRITE, nil) == SQLITE_OK else { return }
    defer { sqlite3_close(db) }
    sqlite3_busy_timeout(db, 2000)
    sqlite3_exec(db, "UPDATE tasks SET status = 'done', closed_at = strftime('%s','now'), "
        + "updated_at = strftime('%s','now') WHERE id = \(id)", nil, nil, nil)
}

@MainActor
final class Model: ObservableObject {
    @Published var running = false
    @Published var busy = false
    @Published var tasks: [BotTask] = []
    @Published var launchAtLogin = SMAppService.mainApp.status == .enabled
    private var timer: Timer?

    init() {
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    func refresh() {
        running = run("/bin/launchctl", ["print", launchdLabel]) == 0
        tasks = loadTasks()
    }

    func taskbot(_ cmd: String) {
        busy = true
        Task.detached {
            run(taskbotPath, [cmd])
            try? await Task.sleep(for: .seconds(1))
            await MainActor.run {
                self.busy = false
                self.refresh()
            }
        }
    }

    func done(_ id: Int) {
        markDone(id)
        refresh()
    }

    func setLaunchAtLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            NSLog("launch at login: \(error)")
        }
        launchAtLogin = SMAppService.mainApp.status == .enabled
    }
}

struct MenuContent: View {
    @ObservedObject var m: Model

    var body: some View {
        Text(m.busy ? "⏳ Секунду…" : m.running ? "🟢 Бот работает" : "⚪️ Бот выключен")
        Button(m.running ? "Выключить бота" : "Включить бота") { m.taskbot(m.running ? "off" : "on") }
            .disabled(m.busy)
        Button("Перезапустить") { m.taskbot("restart") }
            .disabled(m.busy || !m.running)

        Divider()
        Text("Задачи (\(m.tasks.count))")
        if m.tasks.isEmpty {
            Text("Задач нет 🎉")
        }
        ForEach(m.tasks) { t in
            Menu(label(t)) {
                if let key = t.cardKey, let template = cardURLTemplate,
                   let url = URL(string: template.replacingOccurrences(of: "{key}", with: key)) {
                    Button("Открыть карточку \(key)") {
                        NSWorkspace.shared.open(url)
                    }
                }
                Button("✅ Сделал") { m.done(t.id) }
            }
        }

        Divider()
        if let botURL {
            Button("Открыть бота в Telegram") { NSWorkspace.shared.open(botURL) }
        }
        Button("Лог") { run("/usr/bin/open", ["-a", "Console", logPath]) }
        Button("Папка проекта") { NSWorkspace.shared.open(URL(fileURLWithPath: projectPath)) }
        Toggle("Открывать при входе", isOn: Binding(get: { m.launchAtLogin }, set: { m.setLaunchAtLogin($0) }))

        Divider()
        Button("Закрыть панель (бот продолжит работать)") { NSApp.terminate(nil) }
    }

    func label(_ t: BotTask) -> String {
        let title = t.title.count > 60 ? String(t.title.prefix(60)) + "…" : t.title
        return "#\(t.id) \(title)" + (t.due.isEmpty ? "" : " · \(t.due)")
    }
}

@main
struct TaskBotApp: App {
    @StateObject private var m = Model()

    var body: some Scene {
        MenuBarExtra {
            MenuContent(m: m)
        } label: {
            let icon = m.running ? "checklist.checked" : "moon.zzz"
            if m.running && !m.tasks.isEmpty {
                Text("\(Image(systemName: icon)) \(m.tasks.count)")
            } else {
                Image(systemName: icon)
            }
        }
        .menuBarExtraStyle(.menu)
    }
}
