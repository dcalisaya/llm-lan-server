//! Fixed, synthetic tasks. Model output is data, never executable code.
use serde_json::{json, Value};

pub const ROLES: [&str; 4] = ["coding", "assistant", "agent", "automation"];
pub const VERSION: u32 = 1;

#[derive(Clone)]
pub struct Task {
    pub role: &'static str,
    pub id: &'static str,
    pub prompt: String,
    pub turns: Vec<Value>,
    pub expected: Value,
}
impl Task {
    pub fn accepts(&self, answer: &str) -> bool {
        serde_json::from_str::<Value>(answer).is_ok_and(|v| v == self.expected)
    }
}

pub fn suite() -> Vec<Task> {
    let mut tasks = Vec::new();
    let mut add = |role, id, prompt: &str, expected| {
        tasks.push(Task {
            role,
            id,
            prompt: prompt.to_owned(),
            turns: vec![],
            expected,
        })
    };
    add(
        "coding", "trace",
        "Python: xs = [2, 5, 2, 8, 1]; print([x * 2 for x in xs[::-1] if x % 2 == 0]). Return the printed array.",
        json!([16,4,4]),
    );
    add(
        "coding", "boundary",
        "For binary search over an ascending array with inclusive hi, a[mid] < target currently sets lo = mid. Which replacement guarantees progress without skipping a possible match? A: mid - 1, B: mid + 1, C: hi. Return an object with keys patch (letter) and lo (new value when mid=7).",
        json!({"patch":"B","lo":8}),
    );
    add(
        "coding", "counterexample",
        "A Python function intended to sum every item uses sum(xs[:-1]). Give the shortest nonempty array of positive integers exposing the bug, using the smallest possible values. Return keys xs, actual, expected.",
        json!({"xs":[1],"actual":0,"expected":1}),
    );
    add(
        "assistant", "schedule",
        "Agenda del jueves: Ana 09:00, Luis 10:30, Mar 12:00. Luis cancela y Ana pasa a las 13:00. Devuelve solo un arreglo con los nombres de quienes siguen agendados, en orden cronológico.",
        json!(["Mar","Ana"]),
    );
    add(
        "assistant", "grounding",
        "Ficha: el pedido A salió el lunes. No se ha confirmado su entrega. Devuelve un objeto con salida y entrega. Usa el día en minúsculas o null si no consta.",
        json!({"salida":"lunes","entrega":null}),
    );
    add(
        "assistant", "constraints",
        "Elige la opción de menor precio que tenga al menos 16 GB y llegue antes del día 5. A: 16 GB, día 5, $15. B: 32 GB, día 4, $25. C: 8 GB, día 2, $10. D: 16 GB, día 3, $20. Devuelve las claves opcion (letra) y precio (número).",
        json!({"opcion":"D","precio":20}),
    );
    add(
        "agent", "route",
        "Simulate a tool call. Tools: weather(city), calendar(day), search(query). User: What is the weather in Quito? Return an object with tool and args (named parameters). Do not execute anything.",
        json!({"tool":"weather","args":{"city":"Quito"}}),
    );
    add(
        "agent", "clarify",
        "Tool book(city,day) requires both parameters. User: Book a trip to Lima. Return an object with action (call or clarify) and missing (array of missing parameter names). Never invent arguments.",
        json!({"action":"clarify","missing":["day"]}),
    );
    add(
        "agent", "plan",
        "Tools: resolve(name) yields id, fetch(id) yields document, summarize(document) yields text. User wants a summary of a named document. Return the minimal ordered JSON array of tool names.",
        json!(["resolve","fetch","summarize"]),
    );
    add(
        "automation", "extract",
        "Extract from 'Ticket AX-09 | retries: 3 | open: no'. Return an object with exactly ticket (string), retries (integer), open (boolean).",
        json!({"ticket":"AX-09","retries":3,"open":false}),
    );
    add(
        "automation", "aggregate",
        "Rows (code, units): (A,2),(B,1),(A,4),(C,0). Return an object mapping each code with a positive total to its sum.",
        json!({"A":6,"B":1}),
    );
    add(
        "automation", "filter",
        "From events 7:ok, 8:error, 9:ok, 8:error, 4:error return a JSON array of unique numeric error IDs sorted ascending.",
        json!([4,8]),
    );
    tasks
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_grading() {
        let tasks = suite();
        for t in &tasks {
            assert!(t.accepts(&t.expected.to_string()));
            for invalid in [
                "def fizzbuzz(n): return []",
                "null",
                "[]",
                "{}",
                "[16,4,4] extra",
            ] {
                assert!(!t.accepts(invalid))
            }
        }
        for role in ROLES {
            assert_eq!(tasks.iter().filter(|t| t.role == role).count(), 3)
        }
    }
}
