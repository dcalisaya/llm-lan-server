//! SSH dashboard. Operations stay with the same adapters used by the classic console.
use crossterm::event::{self, Event, KeyCode, KeyEventKind, KeyModifiers};
use ratatui::{
    prelude::*,
    widgets::{Block, BorderType, List, ListItem, ListState, Paragraph, Wrap},
};
mod artifacts;
mod benchmark;
mod discovery;
mod gguf;
mod local;
mod proxy;
mod services;
use serde::Serialize;
use std::{
    io::{self, IsTerminal},
    path::Path,
    process::Command,
};

const MENU: [(&str, &str, &str); 10] = [
    (
        "start",
        "Iniciar modelo",
        "Elige un modelo disponible. Se ajusta el contexto al perfil local.",
    ),
    (
        "stop",
        "Detener servicios",
        "Detiene el motor y el proxy. Las solicitudes en curso pueden interrumpirse.",
    ),
    (
        "status",
        "Estado y conexión",
        "Consulta el estado detallado y cómo conectar tu cliente al proxy.",
    ),
    (
        "logs",
        "Registros",
        "Consulta las últimas líneas del motor o del proxy.",
    ),
    (
        "models",
        "Modelos",
        "Revisa los archivos locales y los modelos pendientes.",
    ),
    (
        "proxy",
        "Proxy y motor",
        "Controla el proxy y el modelo por separado en la sesión Rust.",
    ),
    (
        "engines",
        "Motores y versiones",
        "Consulta GitHub o prueba una versión CUDA sin cambiar el registro.",
    ),
    (
        "advanced",
        "Inicio avanzado",
        "Elige manualmente el motor, el modelo y el contexto.",
    ),
    (
        "recommend",
        "Recomendaciones",
        "Consulta el presupuesto estimado por el recomendador Rust.",
    ),
    (
        "benchmark",
        "Medir por rol",
        "Prueba el modelo activo, consulta el historial o compara dos ejecuciones locales.",
    ),
];

#[derive(Serialize, Default)]
struct Snapshot {
    schema_version: u8,
    endpoint: String,
    proxy: String,
    backend: String,
    model: Option<String>,
    models: Vec<String>,
    engines: Vec<String>,
}

fn adapter(action: &str) -> Command {
    let python = if Path::new(".venv/bin/python").is_file() {
        ".venv/bin/python"
    } else {
        "python3"
    };
    let mut cmd = Command::new(python);
    cmd.args(["scripts/console.py", action]);
    cmd
}
#[derive(Default)]
struct App {
    selected: usize,
    confirm: bool,
    view: Option<Snapshot>,
}
enum Next {
    Run,
    Refresh,
    Quit,
}
impl App {
    fn key(&mut self, key: KeyCode) -> Option<Next> {
        use KeyCode::*;
        if self.confirm {
            self.confirm = false;
            return matches!(key, Char('s' | 'S')).then_some(Next::Run);
        }
        match key {
            Esc | Char('q' | '0') => return Some(Next::Quit),
            Char('b') => self.selected = MENU.len() - 1,
            Char('r') => return Some(Next::Refresh),
            Down | Char('j') => self.selected = (self.selected + 1) % MENU.len(),
            Up | Char('k') => self.selected = (self.selected + MENU.len() - 1) % MENU.len(),
            Char(n @ '1'..='9') => self.selected = n as usize - '1' as usize,
            Enter => {
                if MENU[self.selected].0 == "stop" {
                    self.confirm = true
                } else {
                    return Some(Next::Run);
                }
            }
            _ => (),
        }
        None
    }
    fn draw(&self, f: &mut Frame) {
        let area = f.area();
        if area.width < 38 || area.height < 15 {
            f.render_widget(
                Paragraph::new("Amplía la terminal a 38 × 15.\nq · salir"),
                area,
            );
            return;
        }
        let [title, status, body, footer] = Layout::vertical([
            Constraint::Length(1),
            Constraint::Length(2),
            Constraint::Min(11),
            Constraint::Length(1),
        ])
        .areas(area);
        f.render_widget(
            Paragraph::new(
                format!(
                    " LLM LAN Server  /  {} ",
                    services::node()
                        .ok()
                        .flatten()
                        .as_deref()
                        .unwrap_or("local")
                )
                .black()
                .on_cyan()
                .bold(),
            ),
            title,
        );
        let header = match &self.view {
            Some(v) => format!(
                " Proxy: {}   Motor: {}\n {}  {}",
                v.proxy,
                v.backend,
                v.endpoint,
                v.model.as_deref().unwrap_or("")
            ),
            None => " Estado no disponible. Revisa make setup-local.".into(),
        };
        f.render_widget(Paragraph::new(header), status);
        let wide = area.width >= 73;
        let [left, right] = Layout::horizontal([
            Constraint::Length(if wide { 30 } else { area.width }),
            Constraint::Min(0),
        ])
        .areas(body);
        let items = MENU
            .iter()
            .enumerate()
            .map(|(i, (_, label, _))| ListItem::new(format!(" {}  {}", i + 1, label)));
        let panel = |label| {
            Block::bordered()
                .border_type(BorderType::Rounded)
                .border_style(Style::new().dark_gray())
                .title(Line::from(label).cyan().bold())
        };
        let list = List::new(items)
            .block(panel(" Acciones "))
            .highlight_style(Style::new().black().on_cyan().bold());
        f.render_stateful_widget(
            list,
            left,
            &mut ListState::default().with_selected(Some(self.selected)),
        );
        if wide {
            let (_, label, hint) = MENU[self.selected];
            let mut lines = vec![Line::from(hint), Line::default()];
            if let Some(v) = &self.view {
                for (title, values) in [
                    ("Modelos locales", &v.models),
                    ("Versiones CUDA locales", &v.engines),
                ] {
                    lines.push(
                        Line::from(format!("{} · {}", title, values.len()))
                            .cyan()
                            .bold(),
                    );
                    lines.extend(values.iter().take(3).map(|s| Line::from(s.as_str())));
                    if values.len() > 3 {
                        lines.push(Line::from(format!("+ {} más", values.len() - 3)))
                    }
                    lines.push(Line::default());
                }
            }
            f.render_widget(
                Paragraph::new(lines)
                    .wrap(Wrap { trim: true })
                    .block(panel(label)),
                right,
            );
        }
        let help = if self.confirm {
            " ¿Detener motor y proxy? [s/N]".yellow().bold()
        } else if area.width < 64 {
            " ↑↓  Enter  r Actualizar  q Salir".cyan()
        } else {
            " ↑↓ o 1–9 o b Elegir   Enter Abrir   r Actualizar   q Salir".cyan()
        };
        f.render_widget(Paragraph::new(help), footer);
    }
    fn menu(&mut self) -> io::Result<Next> {
        let mut terminal = ratatui::try_init()?;
        let result = (|| loop {
            terminal.draw(|f| self.draw(f))?;
            if let Event::Key(key) = event::read()? {
                if key.kind != KeyEventKind::Press {
                    continue;
                }
                if key.modifiers.contains(KeyModifiers::CONTROL) && key.code == KeyCode::Char('c') {
                    return Ok(Next::Quit);
                }
                let size = terminal.size()?;
                if size.width < 38 || size.height < 15 {
                    self.confirm = false;
                    if matches!(key.code, KeyCode::Esc | KeyCode::Char('q' | '0')) {
                        return Ok(Next::Quit);
                    }
                    continue;
                }
                if let Some(action) = self.key(key.code) {
                    return Ok(action);
                }
            }
        })();
        ratatui::try_restore()?;
        result
    }
}
fn main() -> io::Result<()> {
    let mut args = std::env::args().skip(1);
    if let Some(command) = args.next() {
        if (command == "proxy" || command == "__proxy") && args.len() == 0 {
            return proxy::run(command == "__proxy");
        }
        if command == "benchmark" {
            return benchmark::run(args.collect());
        }
        if command == "recommend" {
            return llm_lan_server_recommend::run(args.collect(), false).map_err(io::Error::other);
        }
        let options: Vec<_> = args.collect();
        if command == "models"
            && matches!(
                options.first().map(String::as_str),
                Some("discover" | "inspect" | "--help" | "-h")
            )
        {
            return artifacts::run(options);
        }
        if matches!(
            command.as_str(),
            "start"
                | "stop"
                | "status"
                | "restart"
                | "engines"
                | "proxy"
                | "node"
                | "model"
                | "__serve"
        ) {
            return services::execute(&command, &options);
        }
        if options.is_empty() || options == ["--json"] {
            match command.as_str() {
                "doctor" => {
                    local::doctor(!options.is_empty());
                    return Ok(());
                }
                "models" => return local::models(!options.is_empty()),
                _ => (),
            }
        }
        return Err(io::Error::other(
            "Uso: llm-lan [benchmark|node|proxy [start|stop|status]|model load|switch|unload|start [modelo]|stop|restart|status|engines|doctor|models|recommend] [--json]",
        ));
    }
    if !io::stdin().is_terminal() || !io::stdout().is_terminal() {
        return Err(io::Error::other(
            "Usa make console-classic sin terminal interactiva.",
        ));
    }
    let mut app = App::default();
    loop {
        app.view = Some(local::snapshot());
        match app.menu()? {
            Next::Quit => return Ok(()),
            Next::Refresh => continue,
            Next::Run => {
                let (action, label, _) = MENU[app.selected];
                println!("\n── {label} ──");
                if action == "benchmark" {
                    if let Err(e) = benchmark::menu() {
                        eprintln!("{e}")
                    }
                } else if action == "start" {
                    if let Err(e) = services::guided() {
                        eprintln!("{e}")
                    }
                } else if action == "stop" || action == "status" {
                    if let Err(e) = services::execute(action, &[]) {
                        eprintln!("{e}")
                    }
                } else if action == "proxy" {
                    if let Err(e) = services::menu() {
                        eprintln!("{e}")
                    }
                } else if action == "models" {
                    if let Err(error) = local::models(false) {
                        eprintln!("{error}")
                    }
                } else if action == "recommend" {
                    local::doctor(false);
                    if let Err(error) = llm_lan_server_recommend::run(Vec::new(), true) {
                        eprintln!("{error}");
                    }
                } else {
                    match adapter(action).status() {
                        Ok(status) if status.success() => (),
                        Ok(_) => println!("Operación cancelada o incompleta."),
                        Err(e) => println!("No se pudo ejecutar la acción: {e}"),
                    }
                }
                println!("Pulsa Enter para volver al panel.");
                if io::stdin().read_line(&mut String::new())? == 0 {
                    return Ok(());
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stop_needs_confirmation() {
        let mut app = App::default();
        assert!(app.key(KeyCode::Char('2')).is_none());
        assert!(app.key(KeyCode::Enter).is_none());
        assert!(app.key(KeyCode::Enter).is_none());
        assert!(app.key(KeyCode::Enter).is_none());
        assert!(matches!(app.key(KeyCode::Char('s')), Some(Next::Run)));
    }
    #[test]
    fn navigation_wraps() {
        let mut app = App::default();
        app.key(KeyCode::Up);
        assert_eq!(MENU[app.selected].0, "benchmark");
        app.key(KeyCode::Down);
        assert_eq!(app.selected, 0);
    }
    #[test]
    fn small_and_wide_terminals() {
        for (w, h) in [(25, 8), (38, 15), (80, 24), (140, 40)] {
            let mut t = Terminal::new(ratatui::backend::TestBackend::new(w, h)).unwrap();
            t.draw(|f| App::default().draw(f)).unwrap();
            let text = format!("{:?}", t.backend().buffer());
            assert!(text.contains(if w < 38 { "Amplía" } else { "Iniciar modelo" }));
        }
    }
}
