pub fn add(a: i32, b: i32) -> i32 {
    a + b
}

#[cfg(test)]
mod tests {
    use std::{env, fs, path::Path};

    fn mark_ran(name: &str) {
        let dir = env::var("TEST_RESULTS_DIR").expect("TEST_RESULTS_DIR");
        fs::write(Path::new(&dir).join(name), "ran\n").expect("marker");
    }

    #[test]
    fn fast() {
        let tier = env::var("TEST_TIER").expect("TEST_TIER");
        assert!(tier == "fast" || tier == "full");
        assert_eq!(super::add(2, 3), 5);
        mark_ran("fast-ran");
    }

    #[test]
    #[ignore = "slow"]
    fn slow() {
        assert_ne!(env::var("TEST_TIER").as_deref(), Ok("fast"), "a slow test ran in the fast tier");
        mark_ran("slow-ran");
    }
}
