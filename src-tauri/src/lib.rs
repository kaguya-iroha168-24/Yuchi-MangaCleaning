use serde::Serialize;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{Manager, State};

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
struct Session {
    base_url: String,
    token: String,
}

#[derive(Default)]
struct BackendState {
    running: Mutex<Option<(Child, Session)>>,
    exiting: std::sync::atomic::AtomicBool,
}

#[cfg(windows)]
static INSTANCE_MUTEX: Mutex<Option<isize>> = Mutex::new(None);
#[cfg(windows)]
static BACKEND_JOB: Mutex<Option<isize>> = Mutex::new(None);

#[cfg(windows)]
fn assign_child_to_kill_on_close_job(child: &Child) {
    use std::os::windows::io::AsRawHandle;
    #[repr(C)]
    struct IoCounters {
        read_op: u64, write_op: u64, other_op: u64,
        read_tr: u64, write_tr: u64, other_tr: u64,
    }
    #[repr(C)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }
    #[repr(C)]
    struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(attrs: *const core::ffi::c_void, name: *const u16) -> isize;
        fn SetInformationJobObject(job: isize, class: u32, info: *const core::ffi::c_void, len: u32) -> i32;
        fn AssignProcessToJobObject(job: isize, process: isize) -> i32;
    }
    let job_handle = {
        let Ok(mut guard) = BACKEND_JOB.lock() else { return; };
        if let Some(h) = *guard {
            h
        } else {
            unsafe {
                let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if h == 0 { return; }
                let mut info: JobObjectExtendedLimitInformation = std::mem::zeroed();
                info.basic_limit_information.limit_flags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                let _ = SetInformationJobObject(
                    h,
                    9, // JobObjectExtendedLimitInformation
                    &info as *const _ as *const core::ffi::c_void,
                    std::mem::size_of::<JobObjectExtendedLimitInformation>() as u32,
                );
                *guard = Some(h);
                h
            }
        }
    };
    unsafe {
        let _ = AssignProcessToJobObject(job_handle, child.as_raw_handle() as isize);
    }
}

#[cfg(windows)]
fn query_system_ram_gb() -> (f64, f64, i64) {
    #[repr(C)]
    struct MemoryStatusEx {
        dw_length: u32,
        dw_memory_load: u32,
        ull_total_phys: u64,
        ull_avail_phys: u64,
        ull_total_page_file: u64,
        ull_avail_page_file: u64,
        ull_total_virtual: u64,
        ull_avail_virtual: u64,
        ull_avail_extended_virtual: u64,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalMemoryStatusEx(buf: *mut MemoryStatusEx) -> i32;
    }
    unsafe {
        let mut status: MemoryStatusEx = std::mem::zeroed();
        status.dw_length = std::mem::size_of::<MemoryStatusEx>() as u32;
        if GlobalMemoryStatusEx(&mut status) != 0 && status.ull_total_phys > 0 {
            let total_gb = (status.ull_total_phys as f64 / (1024.0 * 1024.0 * 1024.0) * 10.0).round() / 10.0;
            let used_bytes = status.ull_total_phys.saturating_sub(status.ull_avail_phys);
            let used_gb = (used_bytes as f64 / (1024.0 * 1024.0 * 1024.0) * 10.0).round() / 10.0;
            return (total_gb, used_gb, status.dw_memory_load as i64);
        }
    }
    (0.0, 0.0, 0)
}

fn workspace() -> Result<PathBuf, String> {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(exe_dir) = exe.parent() {
            let staged = exe_dir.join("runtime/app");
            if staged.join("engine/backend/main.py").is_file() {
                return Ok(staged);
            }
            for ancestor in exe_dir.ancestors() {
                if ancestor.join("engine/backend/main.py").is_file() {
                    return Ok(ancestor.to_path_buf());
                }
            }
        }
    }
    #[cfg(debug_assertions)]
    {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .ok_or("Workspace path unavailable")?
            .to_path_buf();
        if root.join("engine/backend/main.py").is_file() {
            return Ok(root);
        }
    }
    Err("Application backend is missing. Keep the runtime folder beside the executable or run inside the workspace.".into())
}

fn health(port: u16, token: &str) -> bool {
    let mut stream = match TcpStream::connect_timeout(
        &format!("127.0.0.1:{port}").parse().unwrap(),
        Duration::from_millis(350),
    ) {
        Ok(stream) => stream,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(350)));
    let request = format!(
        "GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() { return false; }
    let mut bytes = Vec::new();
    if stream.read_to_end(&mut bytes).is_err() { return false; }
    let response = String::from_utf8_lossy(&bytes);
    response.starts_with("HTTP/1.1 200") && response.contains("\"identity\":\"YuchiVers\"")
}

fn stop_backend(child: &mut Child, session: &Session) {
    let address = session.base_url.trim_start_matches("http://");
    if let Ok(addr) = address.parse() {
        if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) {
            let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
            let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
            let request = format!(
                "POST /v1/shutdown HTTP/1.1\r\nHost: {address}\r\nAuthorization: Bearer {}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                session.token
            );
            let _ = stream.write_all(request.as_bytes());
        }
    }
    let deadline = Instant::now() + Duration::from_secs(2);
    while Instant::now() < deadline {
        if child.try_wait().ok().flatten().is_some() { return; }
        std::thread::sleep(Duration::from_millis(100));
    }
    if child.try_wait().ok().flatten().is_none() {
        #[cfg(windows)] {
            // `child` still holds its open Win32 kernel process HANDLE here,
            // so the OS cannot have reassigned `child.id()` to another process.
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill")
                .args(["/PID", &child.id().to_string(), "/T", "/F"])
                .creation_flags(0x08000000)
                .output();
        }
        let _ = child.kill();
    }
    let _ = child.wait();
}

fn frontend_origin(url: &tauri::Url) -> Result<String, String> {
    let origin = url.origin().ascii_serialization();
    let local_dev = url.scheme() == "http" && url.host_str() == Some("127.0.0.1") && url.port().is_some();
    if local_dev || matches!(origin.as_str(), "http://tauri.localhost" | "https://tauri.localhost") {
        Ok(origin)
    } else if url.scheme() == "tauri" && url.host_str() == Some("localhost") {
        Ok("tauri://localhost".into())
    } else {
        Err("Backend access requires the application's local WebView origin.".into())
    }
}

fn ensure_backend_process(state: &BackendState, origin: Option<&str>) -> Result<(u16, Session, u32), String> {
    let mut guard = state.running.lock().map_err(|_| "Backend state unavailable")?;
    if state.exiting.load(std::sync::atomic::Ordering::SeqCst) {
        return Err("Application is shutting down.".into());
    }
    if let Some((child, session)) = guard.as_mut() {
        if child.try_wait().map_err(|error| error.to_string())?.is_none() {
            let port = tauri::Url::parse(&session.base_url).ok().and_then(|url| url.port()).ok_or("Backend address unavailable")?;
            let pid = child.id();
            return Ok((port, session.clone(), pid));
        }
        *guard = None;
    }
    let root = workspace()?;
    let mut python_candidates = Vec::new();
    if let Some(parent) = root.parent() {
        python_candidates.push(parent.join("python/python.exe"));
    }
    python_candidates.push(root.join(".venv-standalone/Scripts/python.exe"));
    python_candidates.push(root.join(".venv/Scripts/python.exe"));
    let python = python_candidates
        .into_iter()
        .find(|candidate| candidate.is_file())
        .ok_or_else(|| "Python environment missing. Run setup first in the Tauri workspace.".to_string())?;
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|error| error.to_string())?;
    let port = listener.local_addr().map_err(|error| error.to_string())?.port();
    drop(listener);
    let token = uuid::Uuid::new_v4().simple().to_string();
    let cache = root.join(".cache");
    let temp = cache.join("tmp");
    std::fs::create_dir_all(&temp).map_err(|error| error.to_string())?;
    let stderr_log = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(cache.join("backend-stderr.log"))
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());
    let mut command = Command::new(python);
    command.current_dir(&root)
        .args(["-m", "backend.main", "--port", &port.to_string()])
        .env("YUCHI_TAURI_TOKEN", &token)
        .env("YUCHI_PARENT_PID", std::process::id().to_string())
        .env("PYTHONPYCACHEPREFIX", cache.join("pycache"))
        .env("YUCHI_LABS_SETTINGS_DIR", cache.join("settings"))
        .env("TEMP", &temp)
        .env("TMP", &temp)
        .env_remove("PYTHONHOME")
        .env("PYTHONPATH", root.join("engine"))
        .stdout(Stdio::null())
        .stderr(stderr_log);
    if let Some(orig) = origin {
        command.env("YUCHI_FRONTEND_ORIGIN", orig);
    }
    #[cfg(windows)] {
        if let Some(ctime) = current_process_creation_filetime() {
            command.env("YUCHI_PARENT_CREATION_FILETIME", ctime.to_string());
        }
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    let child = command.spawn().map_err(|error| format!("Backend failed to start: {error}"))?;
    #[cfg(windows)]
    assign_child_to_kill_on_close_job(&child);
    let pid = child.id();
    let session = Session { base_url: format!("http://127.0.0.1:{port}"), token };
    *guard = Some((child, session.clone()));
    Ok((port, session, pid))
}

fn read_backend_stderr_tail(cache: &std::path::Path) -> String {
    std::fs::read_to_string(cache.join("backend-stderr.log"))
        .ok()
        .map(|s| {
            let trimmed = s.trim();
            if trimmed.len() > 600 {
                trimmed[trimmed.len() - 600..].to_string()
            } else {
                trimmed.to_string()
            }
        })
        .unwrap_or_default()
}

fn wait_for_backend_healthy(state: &BackendState, port: u16, session: &Session, pid: u32) -> Result<Session, String> {
    let cache = workspace()?.join(".cache");
    let deadline = Instant::now() + Duration::from_secs(20);
    while Instant::now() < deadline {
        if state.exiting.load(std::sync::atomic::Ordering::SeqCst) {
            if let Ok(mut guard) = state.running.lock() {
                if guard.as_ref().map(|(c, _)| c.id()) == Some(pid) {
                    if let Some((mut child, s)) = guard.take() {
                        stop_backend(&mut child, &s);
                    }
                }
            }
            return Err("Application is shutting down.".into());
        }
        if health(port, &session.token) {
            // Safe measurement marker: no session token or request headers.
            let _ = std::fs::write(
                cache.join("backend-ready.json"),
                format!("{{\"backendPid\":{},\"phase\":\"authenticated_backend_healthy\"}}", pid),
            );
            return Ok(session.clone());
        }
        if let Ok(mut guard) = state.running.lock() {
            match guard.as_mut() {
                Some((child, _)) if child.id() == pid => {
                    if child.try_wait().map_err(|error| error.to_string())?.is_some() {
                        *guard = None;
                        let detail = read_backend_stderr_tail(&cache);
                        if detail.is_empty() {
                            return Err("Python backend exited during startup. Check the local runtime and dependencies.".into());
                        }
                        return Err(format!("Python backend exited during startup: {detail}"));
                    }
                }
                _ => return Err("Backend session was replaced or stopped.".into()),
            }
        }
        std::thread::sleep(Duration::from_millis(80));
    }
    if let Ok(mut guard) = state.running.lock() {
        if guard.as_ref().map(|(c, _)| c.id()) == Some(pid) {
            if let Some((mut child, s)) = guard.take() {
                stop_backend(&mut child, &s);
            }
        }
    }
    let detail = read_backend_stderr_tail(&cache);
    if detail.is_empty() {
        Err("Python backend did not pass its health check in 20 seconds.".into())
    } else {
        Err(format!("Python backend did not pass its health check in 20 seconds. Log: {detail}"))
    }
}

#[tauri::command]
async fn bootstrap(app: tauri::AppHandle, window: tauri::WebviewWindow) -> Result<Session, String> {
    // Use the actual native URL, including Tauri CLI's built-in dev server.
    // No token or caller-supplied origin is accepted from React.
    let origin = frontend_origin(&window.url().map_err(|error| error.to_string())?)?;
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<BackendState>();
        let (port, session, pid) = ensure_backend_process(&state, Some(&origin))?;
        wait_for_backend_healthy(&state, port, &session, pid)
    })
    .await
    .map_err(|e| format!("Bootstrap worker failed: {e}"))?
}

#[tauri::command]
async fn get_system_telemetry(state: State<'_, BackendState>) -> Result<serde_json::Value, String> {
    let session = {
        let guard = state.running.lock().map_err(|_| "Backend state unavailable")?;
        guard.as_ref().map(|(_, s)| s.clone())
    };
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(session) = &session {
            let address = session.base_url.trim_start_matches("http://");
            if let Ok(addr) = address.parse() {
                if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) {
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(800)));
                    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
                    let request = format!(
                        "GET /v1/system/telemetry HTTP/1.1\r\nHost: {address}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n\r\n",
                        session.token
                    );
                    if stream.write_all(request.as_bytes()).is_ok() {
                        let mut bytes = Vec::new();
                        if stream.read_to_end(&mut bytes).is_ok() {
                            let response = String::from_utf8_lossy(&bytes);
                            if (response.starts_with("HTTP/1.1 200") || response.starts_with("HTTP/1.0 200"))
                                && !response.to_ascii_lowercase().contains("transfer-encoding: chunked")
                            {
                                if let Some(body_start) = response.find("\r\n\r\n") {
                                    let body = &response[body_start + 4..];
                                    if let Ok(val) = serde_json::from_str::<serde_json::Value>(body) {
                                        return Ok(val);
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        #[cfg(windows)] {
            use std::os::windows::process::CommandExt;
            let mut gpu_name = "Integrated / CPU".to_string();
            let mut gpu_mode = "CPU Mode";
            let mut vram_total_gb = 0.0;
            let mut vram_used_gb = 0.0;
            let mut vram_percent = 0i64;
            let mut driver_version = String::new();

            if let Ok(output) = std::process::Command::new("nvidia-smi")
                .args(["--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"])
                .creation_flags(0x08000000)
                .output()
            {
                if output.status.success() {
                    let text = String::from_utf8_lossy(&output.stdout);
                    if let Some(line) = text.lines().next() {
                        let parts: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
                        if parts.len() >= 4 {
                            gpu_name = parts[0].to_string();
                            gpu_mode = "CUDA";
                            if let (Ok(total_mb), Ok(used_mb)) = (parts[1].parse::<f64>(), parts[2].parse::<f64>()) {
                                vram_total_gb = (total_mb / 1024.0 * 10.0).round() / 10.0;
                                vram_used_gb = (used_mb / 1024.0 * 10.0).round() / 10.0;
                                if total_mb > 0.0 {
                                    vram_percent = ((used_mb / total_mb) * 100.0).round() as i64;
                                }
                            }
                            driver_version = parts[3].to_string();
                        }
                    }
                }
            }

            let short_name = gpu_name.replace("NVIDIA GeForce ", "").replace(" Laptop GPU", "");
            let (ram_total, ram_used, ram_pct) = query_system_ram_gb();
            let host = std::env::var("COMPUTERNAME").unwrap_or_else(|_| "Studio PC".into());

            return Ok(serde_json::json!({
                "device": {
                    "manufacturer": "PC Workstation",
                    "model": host,
                    "displayName": host
                },
                "gpu": {
                    "name": gpu_name,
                    "shortName": short_name,
                    "driverVersion": driver_version,
                    "cudaVersion": "",
                    "mode": gpu_mode,
                    "vramTotalGb": vram_total_gb,
                    "vramUsedGb": vram_used_gb,
                    "vramPercent": vram_percent
                },
                "ram": {
                    "totalGb": ram_total,
                    "usedGb": ram_used,
                    "percent": ram_pct
                },
                "engines": {
                    "backend": if session.is_some() { "ready" } else { "standby" },
                    "yolo": "standby",
                    "ogkalu": "standby",
                    "inpainter": "standby"
                }
            }));
        }

        #[cfg(not(windows))]
        Ok(serde_json::json!({}))
    })
    .await
    .map_err(|e| format!("Telemetry worker failed: {e}"))?
}

#[tauri::command]
async fn reveal_path(path: String) -> Result<bool, String> {
    #[cfg(windows)] {
        tauri::async_runtime::spawn_blocking(move || {
            use std::os::windows::process::CommandExt;
            let p = std::path::Path::new(&path);
            if !p.exists() {
                return Ok(false);
            }
            let canon = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
            let clean = canon.to_string_lossy().trim_start_matches(r"\\?\").to_string();
            if clean.contains('"') || clean.contains('\r') || clean.contains('\n') {
                return Err("Invalid characters in target path.".into());
            }
            let mut cmd = std::process::Command::new("explorer.exe");
            if p.is_file() {
                cmd.raw_arg(format!("/select,\"{clean}\""));
            } else {
                cmd.arg(&clean);
            }
            cmd.creation_flags(0x08000000);
            let _ = cmd.spawn();
            Ok(true)
        })
        .await
        .map_err(|e| format!("Reveal failed: {e}"))?
    }
    #[cfg(not(windows))] {
        let _ = path;
        Ok(false)
    }
}

#[cfg(windows)]
fn pick_folder_modern_win32(title: &str, initial_dir: Option<&str>) -> Result<Option<String>, String> {
    use std::ffi::c_void;
    use std::ptr::{null, null_mut};

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Guid {
        data1: u32,
        data2: u16,
        data3: u16,
        data4: [u8; 8],
    }

    const CLSID_FILE_OPEN_DIALOG: Guid = Guid {
        data1: 0xDC1C5A9C,
        data2: 0xE88A,
        data3: 0x4DDE,
        data4: [0xA5, 0xA1, 0x60, 0xF8, 0x2A, 0x20, 0xAE, 0xF7],
    };
    const IID_IFILE_OPEN_DIALOG: Guid = Guid {
        data1: 0xD57C7288,
        data2: 0xD4AD,
        data3: 0x4768,
        data4: [0xBE, 0x02, 0x9D, 0x96, 0x95, 0x32, 0xD9, 0x60],
    };
    const IID_ISHELL_ITEM: Guid = Guid {
        data1: 0x43826D1E,
        data2: 0xE718,
        data3: 0x42EE,
        data4: [0xBC, 0x55, 0xA1, 0xE2, 0x61, 0xC3, 0x7B, 0xFE],
    };
    const COINIT_APARTMENTTHREADED: u32 = 0x2;
    const CLSCTX_INPROC_SERVER: u32 = 0x1;
    const FOS_PICKFOLDERS: u32 = 0x0000_0020;
    const FOS_FORCEFILESYSTEM: u32 = 0x0000_0040;
    const SIGDN_FILESYSPATH: u32 = 0x8005_8000;
    const HRESULT_CANCELLED: i32 = 0x8007_04C7u32 as i32;

    #[link(name = "ole32")]
    extern "system" {
        fn CoInitializeEx(reserved: *mut c_void, coinit: u32) -> i32;
        fn CoUninitialize();
        fn CoCreateInstance(
            rclsid: *const Guid,
            outer: *mut c_void,
            clsctx: u32,
            riid: *const Guid,
            out: *mut *mut c_void,
        ) -> i32;
        fn CoTaskMemFree(pv: *mut c_void);
    }
    #[link(name = "shell32")]
    extern "system" {
        fn SHCreateItemFromParsingName(
            path: *const u16,
            bind_ctx: *mut c_void,
            riid: *const Guid,
            out: *mut *mut c_void,
        ) -> i32;
    }

    unsafe {
        let init_hr = CoInitializeEx(null_mut(), COINIT_APARTMENTTHREADED);
        let should_uninit = init_hr >= 0;

        let mut dlg_raw: *mut c_void = null_mut();
        let hr = CoCreateInstance(
            &CLSID_FILE_OPEN_DIALOG,
            null_mut(),
            CLSCTX_INPROC_SERVER,
            &IID_IFILE_OPEN_DIALOG,
            &mut dlg_raw,
        );
        if hr < 0 || dlg_raw.is_null() {
            if should_uninit {
                CoUninitialize();
            }
            return Err(format!("Could not create folder dialog (hr=0x{:08X})", hr as u32));
        }

        let vtbl = *(dlg_raw as *const *const *const c_void);
        let release_dlg: extern "system" fn(*mut c_void) -> u32 = std::mem::transmute(*vtbl.add(2));
        let show_fn: extern "system" fn(*mut c_void, isize) -> i32 = std::mem::transmute(*vtbl.add(3));
        let set_options_fn: extern "system" fn(*mut c_void, u32) -> i32 = std::mem::transmute(*vtbl.add(9));
        let get_options_fn: extern "system" fn(*mut c_void, *mut u32) -> i32 = std::mem::transmute(*vtbl.add(10));
        let set_folder_fn: extern "system" fn(*mut c_void, *mut c_void) -> i32 = std::mem::transmute(*vtbl.add(12));
        let set_title_fn: extern "system" fn(*mut c_void, *const u16) -> i32 = std::mem::transmute(*vtbl.add(17));
        let get_result_fn: extern "system" fn(*mut c_void, *mut *mut c_void) -> i32 = std::mem::transmute(*vtbl.add(20));

        let mut opts: u32 = 0;
        let _ = get_options_fn(dlg_raw, &mut opts);
        let _ = set_options_fn(dlg_raw, opts | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM);

        let title_w: Vec<u16> = title.encode_utf16().chain(std::iter::once(0)).collect();
        let _ = set_title_fn(dlg_raw, title_w.as_ptr());

        if let Some(dir) = initial_dir.filter(|d| !d.trim().is_empty() && std::path::Path::new(d).is_dir()) {
            let dir_w: Vec<u16> = dir.encode_utf16().chain(std::iter::once(0)).collect();
            let mut item_raw: *mut c_void = null_mut();
            if SHCreateItemFromParsingName(dir_w.as_ptr(), null_mut(), &IID_ISHELL_ITEM, &mut item_raw) >= 0
                && !item_raw.is_null()
            {
                let _ = set_folder_fn(dlg_raw, item_raw);
                let item_vtbl = *(item_raw as *const *const *const c_void);
                let release_item: extern "system" fn(*mut c_void) -> u32 = std::mem::transmute(*item_vtbl.add(2));
                release_item(item_raw);
            }
        }

        let show_hr = show_fn(dlg_raw, 0);
        let mut chosen: Option<String> = None;
        if show_hr >= 0 {
            let mut res_raw: *mut c_void = null_mut();
            if get_result_fn(dlg_raw, &mut res_raw) >= 0 && !res_raw.is_null() {
                let res_vtbl = *(res_raw as *const *const *const c_void);
                let release_res: extern "system" fn(*mut c_void) -> u32 = std::mem::transmute(*res_vtbl.add(2));
                let get_name_fn: extern "system" fn(*mut c_void, u32, *mut *mut u16) -> i32 =
                    std::mem::transmute(*res_vtbl.add(5));
                let mut name_ptr: *mut u16 = null_mut();
                if get_name_fn(res_raw, SIGDN_FILESYSPATH, &mut name_ptr) >= 0 && !name_ptr.is_null() {
                    let mut len = 0usize;
                    while *name_ptr.add(len) != 0 {
                        len += 1;
                    }
                    let slice = std::slice::from_raw_parts(name_ptr, len);
                    let path_str = String::from_utf16_lossy(slice).trim().to_string();
                    if !path_str.is_empty() {
                        chosen = Some(path_str);
                    }
                    CoTaskMemFree(name_ptr as *mut c_void);
                }
                release_res(res_raw);
            }
        } else if show_hr != HRESULT_CANCELLED {
            release_dlg(dlg_raw);
            if should_uninit {
                CoUninitialize();
            }
            return Err(format!("Folder dialog error (hr=0x{:08X})", show_hr as u32));
        }

        let _ = null::<u16>();
        release_dlg(dlg_raw);
        if should_uninit {
            CoUninitialize();
        }
        Ok(chosen)
    }
}

#[tauri::command]
async fn pick_export_directory(initial_dir: Option<String>, title: Option<String>) -> Result<Option<String>, String> {
    #[cfg(windows)] {
        tauri::async_runtime::spawn_blocking(move || {
            let dialog_title = title
                .as_deref()
                .map(str::trim)
                .filter(|t| !t.is_empty())
                .unwrap_or("Pilih Folder");
            pick_folder_modern_win32(dialog_title, initial_dir.as_deref())
        })
        .await
        .map_err(|e| format!("Folder picker failed: {e}"))?
    }
    #[cfg(not(windows))] {
        let _ = (initial_dir, title);
        Ok(None)
    }
}

#[tauri::command]
async fn open_exported_file(path: String, prefer_krita: bool) -> Result<bool, String> {
    #[cfg(windows)] {
        tauri::async_runtime::spawn_blocking(move || {
            use std::os::windows::process::CommandExt;
            let p = std::path::Path::new(&path);
            if !p.is_file() {
                return Ok(false);
            }
            let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
            let allowed = matches!(
                ext.as_str(),
                "png" | "jpg" | "jpeg" | "webp" | "pdf" | "cbz" | "zip" | "epub" | "psd" | "ora" | "kra" | "yui" | "yuchiclean" | "mangaclean" | "json" | "txt"
            );
            if !allowed {
                return Err(format!("Opening file type '.{ext}' is not permitted."));
            }
            let canon = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
            let clean = canon.to_string_lossy().trim_start_matches(r"\\?\").to_string();
            if prefer_krita {
                let mut candidates: Vec<std::path::PathBuf> = Vec::new();
                if let Ok(pf) = std::env::var("ProgramFiles") {
                    candidates.push(std::path::Path::new(&pf).join("Krita (x64)").join("bin").join("krita.exe"));
                    candidates.push(std::path::Path::new(&pf).join("Krita").join("bin").join("krita.exe"));
                }
                if let Ok(pf86) = std::env::var("ProgramFiles(x86)") {
                    candidates.push(std::path::Path::new(&pf86).join("Krita").join("bin").join("krita.exe"));
                }
                if let Ok(local) = std::env::var("LOCALAPPDATA") {
                    candidates.push(std::path::Path::new(&local).join("Programs").join("Krita").join("bin").join("krita.exe"));
                }
                if let Some(found) = candidates.into_iter().find(|c| c.is_file()) {
                    let _ = std::process::Command::new(found).arg(&clean).spawn();
                    return Ok(true);
                }
                if let Ok(where_out) = std::process::Command::new("where")
                    .arg("krita")
                    .creation_flags(0x08000000)
                    .output()
                {
                    if where_out.status.success() {
                        let first = String::from_utf8_lossy(&where_out.stdout)
                            .lines()
                            .next()
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        if !first.is_empty() {
                            let _ = std::process::Command::new(first).arg(&clean).spawn();
                            return Ok(true);
                        }
                    }
                }
            }
            // Direct Win32 ShellExecuteW (no cmd.exe shell interpolation)
            #[link(name = "shell32")]
            extern "system" {
                fn ShellExecuteW(
                    hwnd: isize,
                    op: *const u16,
                    file: *const u16,
                    params: *const u16,
                    dir: *const u16,
                    show_cmd: i32,
                ) -> isize;
            }
            let op_w: Vec<u16> = "open\0".encode_utf16().collect();
            let file_w: Vec<u16> = format!("{clean}\0").encode_utf16().collect();
            let rc = unsafe {
                ShellExecuteW(0, op_w.as_ptr(), file_w.as_ptr(), std::ptr::null(), std::ptr::null(), 1)
            };
            Ok(rc > 32)
        })
        .await
        .map_err(|e| format!("Open file failed: {e}"))?
    }
    #[cfg(not(windows))] {
        let _ = (path, prefer_krita);
        Ok(false)
    }
}

#[tauri::command]
async fn open_external_url(url: String) -> Result<bool, String> {
    let parsed = tauri::Url::parse(url.trim()).map_err(|e| format!("Invalid URL: {e}"))?;
    if parsed.scheme() != "https" {
        return Err("Only https URLs are allowed.".into());
    }
    let clean = parsed.to_string();
    #[cfg(windows)] {
        tauri::async_runtime::spawn_blocking(move || {
            #[link(name = "shell32")]
            extern "system" {
                fn ShellExecuteW(
                    hwnd: isize,
                    op: *const u16,
                    file: *const u16,
                    params: *const u16,
                    dir: *const u16,
                    show_cmd: i32,
                ) -> isize;
            }
            let op_w: Vec<u16> = "open\0".encode_utf16().collect();
            let url_w: Vec<u16> = format!("{clean}\0").encode_utf16().collect();
            let rc = unsafe {
                ShellExecuteW(0, op_w.as_ptr(), url_w.as_ptr(), std::ptr::null(), std::ptr::null(), 1)
            };
            Ok(rc > 32)
        })
        .await
        .map_err(|e| format!("Open URL failed: {e}"))?
    }
    #[cfg(not(windows))] {
        let _ = clean;
        Ok(false)
    }
}

#[cfg(test)]
mod tests {
    use super::frontend_origin;
    #[test]
    fn actual_native_origins_only() {
        for (url, expected) in [
            ("http://127.0.0.1:49173/index.html", "http://127.0.0.1:49173"),
            ("http://tauri.localhost/", "http://tauri.localhost"),
            ("https://tauri.localhost/", "https://tauri.localhost"),
            ("tauri://localhost/", "tauri://localhost"),
        ] { assert_eq!(frontend_origin(&tauri::Url::parse(url).unwrap()).unwrap(), expected); }
        for url in ["https://example.com/", "http://127.0.0.1/", "http://localhost:49173/", "http://192.168.1.2:49173/"] {
            assert!(frontend_origin(&tauri::Url::parse(url).unwrap()).is_err());
        }
    }
}

#[cfg(windows)]
fn current_process_creation_filetime() -> Option<u64> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcess() -> isize;
        fn GetProcessTimes(process: isize, creation: *mut u64, exit: *mut u64, kernel: *mut u64, user: *mut u64) -> i32;
    }
    unsafe {
        let (mut ctime, mut etime, mut ktime, mut utime) = (0u64, 0u64, 0u64, 0u64);
        if GetProcessTimes(GetCurrentProcess(), &mut ctime, &mut etime, &mut ktime, &mut utime) != 0 {
            Some(ctime)
        } else {
            None
        }
    }
}

#[cfg(windows)]
fn process_image_path(pid: u32) -> Option<PathBuf> {
    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
        fn QueryFullProcessImageNameW(process: isize, flags: u32, buf: *mut u16, size: *mut u32) -> i32;
        fn CloseHandle(handle: isize) -> i32;
    }
    unsafe {
        let handle = OpenProcess(0x1000, 0, pid);
        if handle == 0 { return None; }
        let mut buf = [0u16; 1024];
        let mut size = buf.len() as u32;
        let ok = QueryFullProcessImageNameW(handle, 0, buf.as_mut_ptr(), &mut size);
        CloseHandle(handle);
        if ok == 0 || size == 0 { return None; }
        let raw = String::from_utf16_lossy(&buf[..size as usize]);
        std::fs::canonicalize(&raw).ok().or_else(|| Some(PathBuf::from(raw)))
    }
}

#[cfg(windows)]
fn find_and_focus_same_exe_window() -> (Option<u32>, bool) {
    #[repr(C)]
    struct ProcessEntry32W {
        dw_size: u32,
        cnt_usage: u32,
        th32_process_id: u32,
        th32_default_heap_id: usize,
        th32_module_id: u32,
        cnt_threads: u32,
        th32_parent_process_id: u32,
        pc_pri_class_base: i32,
        dw_flags: u32,
        sz_exe_file: [u16; 260],
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateToolhelp32Snapshot(flags: u32, pid: u32) -> isize;
        fn Process32FirstW(snapshot: isize, entry: *mut ProcessEntry32W) -> i32;
        fn Process32NextW(snapshot: isize, entry: *mut ProcessEntry32W) -> i32;
        fn CloseHandle(handle: isize) -> i32;
    }
    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(cb: unsafe extern "system" fn(isize, isize) -> i32, lparam: isize) -> i32;
        fn GetWindowThreadProcessId(hwnd: isize, pid: *mut u32) -> u32;
        fn IsWindowVisible(hwnd: isize) -> i32;
        fn IsWindowEnabled(hwnd: isize) -> i32;
        fn IsIconic(hwnd: isize) -> i32;
        fn ShowWindow(hwnd: isize, cmd: i32) -> i32;
        fn SetForegroundWindow(hwnd: isize) -> i32;
        fn GetClassNameW(hwnd: isize, buf: *mut u16, max: i32) -> i32;
    }
    let self_pid = std::process::id();
    let Some(self_exe) = std::env::current_exe().ok().and_then(|p| std::fs::canonicalize(&p).ok().or(Some(p))) else {
        return (None, false);
    };
    struct WindowProbe {
        self_pid: u32,
        self_exe: PathBuf,
        matched_pid: Option<u32>,
        focused_hwnd: isize,
    }
    unsafe extern "system" fn callback(hwnd: isize, lparam: isize) -> i32 {
        let probe = &mut *(lparam as *mut WindowProbe);
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if pid != 0 && pid != probe.self_pid && IsWindowVisible(hwnd) != 0 && IsWindowEnabled(hwnd) != 0 {
            let mut cls = [0u16; 64];
            let len = GetClassNameW(hwnd, cls.as_mut_ptr(), cls.len() as i32);
            if len > 0 && String::from_utf16_lossy(&cls[..len as usize]) == "Tauri Window" {
                if process_image_path(pid).as_ref() == Some(&probe.self_exe) {
                    probe.matched_pid = Some(pid);
                    probe.focused_hwnd = hwnd;
                    return 0;
                }
            }
        }
        1
    }
    let mut probe = WindowProbe {
        self_pid,
        self_exe: self_exe.clone(),
        matched_pid: None,
        focused_hwnd: 0,
    };
    unsafe {
        EnumWindows(callback, &mut probe as *mut WindowProbe as isize);
        if probe.focused_hwnd != 0 {
            if IsIconic(probe.focused_hwnd) != 0 {
                let _ = ShowWindow(probe.focused_hwnd, 9); // SW_RESTORE
            }
            let _ = SetForegroundWindow(probe.focused_hwnd);
            return (probe.matched_pid, true);
        }
        let snap = CreateToolhelp32Snapshot(0x00000002, 0);
        if snap != -1 && snap != 0 {
            let mut entry: ProcessEntry32W = std::mem::zeroed();
            entry.dw_size = std::mem::size_of::<ProcessEntry32W>() as u32;
            let mut ok = Process32FirstW(snap, &mut entry);
            while ok != 0 {
                let pid = entry.th32_process_id;
                if pid != 0 && pid != self_pid && process_image_path(pid).as_ref() == Some(&self_exe) {
                    CloseHandle(snap);
                    return (Some(pid), false);
                }
                ok = Process32NextW(snap, &mut entry);
            }
            CloseHandle(snap);
        }
    }
    (None, false)
}

#[cfg(windows)]
fn acquire_instance_mutex(root: &std::path::Path) -> bool {
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateMutexW(attrs: *const core::ffi::c_void, initial_owner: i32, name: *const u16) -> isize;
        fn WaitForSingleObject(handle: isize, milliseconds: u32) -> u32;
        fn CloseHandle(handle: isize) -> i32;
    }
    let canon = std::fs::canonicalize(root).unwrap_or_else(|_| root.to_path_buf());
    let key = canon.to_string_lossy().to_lowercase();
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in key.as_bytes() {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    let mut wide_name: Vec<u16> = format!("Local\\YuchiVersLabsYuchiClean_{hash:016x}").encode_utf16().collect();
    wide_name.push(0);
    unsafe {
        let handle = CreateMutexW(std::ptr::null(), 0, wide_name.as_ptr());
        if handle == 0 {
            return true;
        }
        let wait = WaitForSingleObject(handle, 400);
        if wait == 0x00000000 || wait == 0x00000080 {
            if let Ok(mut guard) = INSTANCE_MUTEX.lock() {
                *guard = Some(handle);
            }
            true
        } else {
            CloseHandle(handle);
            false
        }
    }
}

#[cfg(windows)]
fn release_instance_mutex() {
    #[link(name = "kernel32")]
    extern "system" {
        fn ReleaseMutex(handle: isize) -> i32;
        fn CloseHandle(handle: isize) -> i32;
    }
    if let Ok(mut guard) = INSTANCE_MUTEX.lock() {
        if let Some(handle) = guard.take() {
            unsafe {
                let _ = ReleaseMutex(handle);
                let _ = CloseHandle(handle);
            }
        }
    }
}

#[cfg(windows)]
fn record_and_notify_startup_guard(
    root: &std::path::Path,
    status: &str,
    reason: &str,
    existing_pid: Option<u32>,
    focused: bool,
    message: &str,
) {
    let cache = root.join(".cache");
    let _ = std::fs::create_dir_all(&cache);
    let ts = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
    let report = serde_json::json!({
        "status": status,
        "reason": reason,
        "existingPid": existing_pid,
        "focusedExistingWindow": focused,
        "guardedPid": std::process::id(),
        "message": message,
        "timestampMs": ts,
    });
    let _ = std::fs::write(
        cache.join("startup-guard.json"),
        serde_json::to_string_pretty(&report).unwrap_or_default(),
    );
    eprintln!("[YuchiVers Startup Guard] {message}");
    if !focused && std::env::var("YUCHI_SUPPRESS_STARTUP_DIALOG").ok().as_deref() != Some("1") {
        #[link(name = "user32")]
        extern "system" {
            fn MessageBoxTimeoutW(
                hwnd: isize,
                text: *const u16,
                caption: *const u16,
                utype: u32,
                wlanguage: u16,
                milliseconds: u32,
            ) -> i32;
        }
        let mut text_w: Vec<u16> = message.encode_utf16().collect();
        text_w.push(0);
        let mut title_w: Vec<u16> = "YuchiVers".encode_utf16().collect();
        title_w.push(0);
        unsafe {
            // MB_OK (0) | MB_ICONINFORMATION (0x40) | MB_SETFOREGROUND (0x10000)
            let _ = MessageBoxTimeoutW(0, text_w.as_ptr(), title_w.as_ptr(), 0x00010040, 0, 2500);
        }
    }
}

fn check_webview_profile_available(data: &std::path::Path) -> Result<(), String> {
    std::fs::create_dir_all(data).map_err(|e| e.to_string())?;
    let lock_file = data.join("EBWebView/Default/LOCK");
    if lock_file.is_file() {
        let mut last_err = None;
        for _ in 0..5 {
            match std::fs::OpenOptions::new().read(true).write(true).open(&lock_file) {
                Ok(_handle) => return Ok(()),
                Err(err) => {
                    last_err = Some(err.to_string());
                    std::thread::sleep(Duration::from_millis(100));
                }
            }
        }
        if let Some(err) = last_err {
            return Err(format!("EBWebView/Default/LOCK is in use: {err}"));
        }
    }
    Ok(())
}

fn shutdown_owned_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<BackendState>() {
        state.exiting.store(true, std::sync::atomic::Ordering::SeqCst);
        if let Ok(mut guard) = state.running.lock() {
            if let Some((mut child, session)) = guard.take() {
                stop_backend(&mut child, &session);
            }
        }
    }
    if let Ok(root) = workspace() {
        let _ = std::fs::remove_file(root.join(".cache/backend-ready.json"));
    }
}

pub fn run() {
    tauri::Builder::default()
        .manage(BackendState::default())
        .setup(|app| {
            let root = workspace().map_err(std::io::Error::other)?;
            #[cfg(windows)]
            if !acquire_instance_mutex(&root) {
                let (existing_pid, focused) = find_and_focus_same_exe_window();
                let msg = if focused {
                    format!(
                        "YuchiVers sudah berjalan (PID {}). Jendela yang terbuka telah difokuskan; instance baru keluar dengan aman agar perubahan yang belum disimpan tetap terlindungi.",
                        existing_pid.unwrap_or(0)
                    )
                } else {
                    format!(
                        "YuchiVers sudah berjalan atau sedang memuat dari folder ini (PID {}). Instance baru keluar dengan aman tanpa menghentikan proses yang ada.",
                        existing_pid.unwrap_or(0)
                    )
                };
                record_and_notify_startup_guard(
                    &root,
                    "blocked_already_running",
                    if focused { "existing_window_focused" } else { "existing_instance_active" },
                    existing_pid,
                    focused,
                    &msg,
                );
                std::process::exit(0);
            }
            let data = root.join(".cache/webview");
            if let Err(lock_err) = check_webview_profile_available(&data) {
                #[cfg(windows)]
                {
                    let (existing_pid, focused) = find_and_focus_same_exe_window();
                    let msg = format!(
                        "Profil WebView (.cache/webview) sedang digunakan atau terkunci ({lock_err}). Instance baru keluar dengan aman tanpa menghentikan proses lain agar data yang belum disimpan tetap aman."
                    );
                    record_and_notify_startup_guard(
                        &root,
                        "blocked_webview_locked",
                        "webview_profile_in_use",
                        existing_pid,
                        focused,
                        &msg,
                    );
                    release_instance_mutex();
                    std::process::exit(0);
                }
                #[cfg(not(windows))]
                return Err(std::io::Error::other(lock_err).into());
            }
            #[cfg(not(debug_assertions))]
            if let Some(state) = app.try_state::<BackendState>() {
                if let Ok((port, session, pid)) = ensure_backend_process(&state, None) {
                    let app_handle = app.handle().clone();
                    std::thread::spawn(move || {
                        if let Some(st) = app_handle.try_state::<BackendState>() {
                            let _ = wait_for_backend_healthy(&st, port, &session, pid);
                        }
                    });
                }
            }
            let config = app.config().app.windows[0].clone();
            if let Err(error) = tauri::WebviewWindowBuilder::from_config(app, &config)
                .and_then(|builder| builder.data_directory(data.clone()).build())
            {
                shutdown_owned_backend(app.handle());
                #[cfg(windows)]
                {
                    let (existing_pid, focused) = find_and_focus_same_exe_window();
                    let msg = format!(
                        "Profil WebView (.cache/webview) sedang digunakan atau terkunci ({error}). Instance baru keluar dengan aman tanpa menghentikan proses lain agar data yang belum disimpan tetap aman."
                    );
                    record_and_notify_startup_guard(
                        &root,
                        "blocked_webview_locked",
                        "webview_profile_in_use",
                        existing_pid,
                        focused,
                        &msg,
                    );
                    release_instance_mutex();
                    std::process::exit(0);
                }
                #[cfg(not(windows))]
                return Err(error.into());
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![bootstrap, get_system_telemetry, reveal_path, pick_export_directory, open_exported_file, open_external_url])
        .build(tauri::generate_context!())
        .expect("Failed to build YuchiVers")
        .run(|app, event| {
            match event {
                tauri::RunEvent::WindowEvent { event: tauri::WindowEvent::Destroyed, .. } => {
                    shutdown_owned_backend(app);
                }
                tauri::RunEvent::Exit => {
                    shutdown_owned_backend(app);
                    #[cfg(windows)]
                    release_instance_mutex();
                }
                _ => {}
            }
        });
}
