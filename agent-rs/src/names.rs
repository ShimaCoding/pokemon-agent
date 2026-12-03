//! Pokémon names as PokeAPI slugs: the Rust twin of `backend.agent.pokemon_slug`.
//!
//! The MCP server only lowercases, so "Mr. Mime" or "Farfetch'd" reach PokeAPI as written and
//! fail. Both engines must rewrite the same way: `backend/tests/fixtures/pokemon_slugs.json` is
//! asserted by a Python test and by the one below.

use std::collections::{HashMap, HashSet};

use serde_json::Value;
use unicode_normalization::UnicodeNormalization;
use unicode_normalization::char::is_combining_mark;

/// The PokeAPI slug for a name as a user writes it. Format only: never another species.
pub fn pokemon_slug(name: &str, default_forms: &HashMap<String, String>) -> String {
    let lowered = name.trim().to_lowercase().replace('♀', "-f").replace('♂', "-m");
    let mut slug = String::with_capacity(lowered.len());
    for c in lowered.nfkd().filter(|c| !is_combining_mark(*c)) {
        let c = if c.is_whitespace() || matches!(c, '.' | '_' | ':') {
            '-'
        } else {
            c
        };
        let keep = c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-';
        // Separators collapse into one hyphen; the other characters are dropped.
        if keep && !(c == '-' && slug.ends_with('-')) {
            slug.push(c);
        }
    }
    let slug = slug.trim_matches('-');
    if slug.is_empty() {
        return name.to_owned();
    }
    default_forms.get(slug).cloned().unwrap_or_else(|| slug.to_owned())
}

/// Rewrites the name arguments of a tool input in place (a name or a list of names).
pub fn normalize_input(input: &mut Value, name_args: &HashSet<String>, default_forms: &HashMap<String, String>) {
    let Some(object) = input.as_object_mut() else {
        return;
    };
    for (key, value) in object.iter_mut() {
        if !name_args.contains(key) {
            continue;
        }
        match value {
            Value::String(name) => *name = pokemon_slug(name, default_forms),
            Value::Array(items) => {
                for item in items {
                    if let Value::String(name) = item {
                        *name = pokemon_slug(name, default_forms);
                    }
                }
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[derive(serde::Deserialize)]
    struct Fixture {
        default_forms: HashMap<String, String>,
        cases: Vec<(String, String)>,
    }

    fn fixture() -> Fixture {
        serde_json::from_str(include_str!("../../backend/tests/fixtures/pokemon_slugs.json")).unwrap()
    }

    #[test]
    fn slugs_match_the_python_engine() {
        let fixture = fixture();
        assert!(fixture.cases.len() >= 20);
        for (name, expected) in &fixture.cases {
            assert_eq!(&pokemon_slug(name, &fixture.default_forms), expected, "{name:?}");
        }
    }

    #[test]
    fn only_name_arguments_are_rewritten() {
        let fixture = fixture();
        let name_args = HashSet::from(["pokemon".to_owned(), "pokemon_names".to_owned()]);
        let mut input = json!({"pokemon": "Mr. Mime", "pokemon_names": ["Giratina", 25], "language": "Mr. Mime"});
        normalize_input(&mut input, &name_args, &fixture.default_forms);
        assert_eq!(
            input,
            json!({"pokemon": "mr-mime", "pokemon_names": ["giratina-altered", 25], "language": "Mr. Mime"})
        );
    }
}
