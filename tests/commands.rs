use std::process::Command;

#[test]
fn commands_need_no_window_or_app_home() {
    let home = std::env::temp_dir().join(format!(
        "herdr-app-commands-{}-{}",
        std::process::id(),
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos(),
    ));
    let output = Command::new(env!("CARGO_BIN_EXE_herdr-app"))
        .arg("commands")
        .env("HERDR_APP_HOME", &home)
        .output()
        .unwrap();
    assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
    let commands: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    let commands = commands.as_array().unwrap();
    assert!(!commands.is_empty());
    assert!(commands.iter().any(|c| c["name"] == "pane.split"));
    for command in commands {
        assert!(command["name"].is_string());
        assert!(command["about"].is_string());
        assert!(command["args"].is_array());
    }
    assert!(!home.exists(), "listing commands must not initialize an app home");
}

#[cfg(windows)]
#[test]
fn windows_ignores_a_stale_slot_without_a_view_directory() {
    let home = std::env::temp_dir().join(format!(
        "hw-{}-{}",
        std::process::id(),
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos(),
    ));
    std::fs::create_dir_all(home.join("instances")).unwrap();
    drop(std::fs::File::create(home.join("instances/2.lock")).unwrap());
    let output_path = home.join("windows-output.json");
    let stdout = std::fs::File::create(&output_path).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_herdr-app"))
        .arg("windows")
        .env("HERDR_APP_HOME", &home)
        .stdout(stdout)
        .output()
        .unwrap();
    assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
    let windows: serde_json::Value = serde_json::from_slice(&std::fs::read(output_path).unwrap()).unwrap();
    assert_eq!(windows, serde_json::json!([]));
    std::fs::remove_dir_all(home).unwrap();
}
