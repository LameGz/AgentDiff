// agentdiff 桌面壳(Tauri 2, codeg 同款形态):
// 启动拉起 FastAPI sidecar(PyInstaller 打包的 agentdiff-server) → 健康探活
// → 显示主窗口(加载 127.0.0.1:18096)。关窗=收进托盘, 退出=杀 sidecar。
// 单实例: 二次启动聚焦已有窗口。托盘: 显示/浏览器版/开机自启/退出。
use std::net::TcpStream;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem},
    tray::TrayIconBuilder,
    Emitter, Manager, WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt as _};
use tauri_plugin_opener::OpenerExt as _;
#[cfg(windows)]
use std::os::windows::process::CommandExt as _;

const PORT: u16 = 18096;
const APP_URL: &str = "http://127.0.0.1:18096/";

/// sidecar 进程句柄(退出时杀); Mutex 让 tray 退出 handler 可取走。
struct ServerProc(Mutex<Option<Child>>);

fn spawn_server(app: &tauri::App) -> Result<Child, Box<dyn std::error::Error>> {
    // externalBin 解析: 安装目录内与主程序同级的 agentdiff-server.exe
    let dir = app.path().resource_dir()?;
    let candidates = [
        dir.join("agentdiff-server-x86_64-pc-windows-msvc.exe"),
        dir.join("agentdiff-server.exe"),
    ];
    let exe = candidates
        .iter()
        .find(|p| p.exists())
        .ok_or("sidecar agentdiff-server 未找到")?;

    #[cfg(windows)]
    let mut cmd = {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let mut c = Command::new(exe);
        c.creation_flags(CREATE_NO_WINDOW);
        c
    };
    #[cfg(not(windows))]
    let mut cmd = Command::new(exe);

    Ok(cmd
        .env("AGENTDIFF_PORT", PORT.to_string())
        .spawn()?)
}

/// 服务探活: TCP 连上 18096 即算就绪(比 HTTP 依赖少)。
fn wait_ready() -> bool {
    for _ in 0..150 {
        if TcpStream::connect(("127.0.0.1", PORT)).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    false
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            // 二次启动: 聚焦既有窗口(桌面应用惯例)
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            None,
        ))
        .setup(|app| {
            // ① sidecar
            let child = spawn_server(app).map_err(|e| {
                eprintln!("[agentdiff] sidecar 启动失败: {e}");
                e
            })?;
            app.manage(ServerProc(Mutex::new(Some(child))));

            // ② 探活后显示窗口(窗口在 conf 里 visible:false, 防白屏)
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                if wait_ready() {
                    if let Some(w) = handle.get_webview_window("main") {
                        let _ = w.show();
                        let _ = w.set_focus();
                    }
                } else {
                    eprintln!("[agentdiff] 服务 30s 未就绪");
                }
            });

            // ③ 托盘
            let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let web = MenuItem::with_id(app, "web", "在浏览器打开", true, None::<&str>)?;
            let autostart = CheckMenuItem::with_id(
                app,
                "autostart",
                "开机自启",
                true,
                app.autolaunch().is_enabled().unwrap_or(false),
                None::<&str>,
            )?;
            let sep = tauri::menu::PredefinedMenuItem::separator(app)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &web, &autostart, &sep, &quit])?;

            let tray = TrayIconBuilder::with_id("main-tray")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("AgentDiff · 项目协作工作台")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "web" => {
                        let _ = app.opener().open_url(APP_URL, None::<&str>);
                    }
                    "autostart" => {
                        let on = app.autolaunch().is_enabled().unwrap_or(false);
                        let _ = if on {
                            app.autolaunch().disable()
                        } else {
                            app.autolaunch().enable()
                        };
                    }
                    "quit" => {
                        app.emit("tray-quit", ()).ok();
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    // 左键单击 = 显示窗口(菜单只挂右键)
                    if let tauri::tray::TrayIconEvent::Click { button, .. } = event {
                        if button == tauri::tray::MouseButton::Left {
                            if let Some(w) = tray.app_handle().get_webview_window("main") {
                                let _ = w.show();
                                let _ = w.set_focus();
                            }
                        }
                    }
                })
                .build(app)?;
            app.manage(tray); // 保活, 否则托盘被 drop 后消失
            Ok(())
        })
        .on_window_event(|window, event| {
            // 关窗 = 收进托盘(服务继续跑, MCP 客户端不受影响); 真退出走托盘
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let tauri::RunEvent::ExitRequested { .. } = event {
                // 杀 sidecar(桌面版服务生命周期=应用生命周期)
                if let Some(sp) = app_handle.try_state::<ServerProc>() {
                    if let Ok(mut guard) = sp.0.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                        }
                    }
                }
            }
        });
}
