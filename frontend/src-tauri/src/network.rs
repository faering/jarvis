//! The device's own network status (#229), from NetworkManager on the system bus. Event-driven:
//! NetworkManager's `PropertiesChanged` signals trigger a re-read, and the UI gets
//! `network-status` only when the snapshot changed. Without NetworkManager (dev machines, CI)
//! there is no status and the UI hides the pill. Only this side touches the host (ADR 0013).

use std::sync::Mutex;

use futures_util::StreamExt;
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, Runtime, State};
use zbus::message::Type as MessageType;
use zbus::proxy::{Builder as ProxyBuilder, CacheProperties};
use zbus::{Connection, MatchRule, MessageStream, OwnedObjectPath, Proxy};

/// The event the UI listens for; its payload is a `NetworkStatus`, or null without NetworkManager.
pub const EVENT: &str = "network-status";

const NM: &str = "org.freedesktop.NetworkManager";
const NM_PATH: &str = "/org/freedesktop/NetworkManager";
const ACTIVE: &str = "org.freedesktop.NetworkManager.Connection.Active";
const WIRELESS: &str = "org.freedesktop.NetworkManager.Device.Wireless";
const ACCESS_POINT: &str = "org.freedesktop.NetworkManager.AccessPoint";
const WIFI_TYPE: &str = "802-11-wireless";
const ETHERNET_TYPE: &str = "802-3-ethernet";

/// NetworkManager's `NMConnectivityState`, by name.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Connectivity {
    Unknown,
    None,
    Portal,
    Limited,
    Full,
}

impl Connectivity {
    pub fn from_nm(value: u32) -> Self {
        match value {
            1 => Self::None,
            2 => Self::Portal,
            3 => Self::Limited,
            4 => Self::Full,
            _ => Self::Unknown,
        }
    }

    fn as_str(self) -> &'static str {
        match self {
            Self::Unknown => "unknown",
            Self::None => "none",
            Self::Portal => "portal",
            Self::Limited => "limited",
            Self::Full => "full",
        }
    }
}

/// What carries the primary connection.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Wifi,
    Ethernet,
    Other,
    None,
}

impl Kind {
    /// From the active connection's `Type`; an empty type means no primary connection.
    pub fn from_nm(conn_type: &str) -> Self {
        match conn_type {
            "" => Self::None,
            WIFI_TYPE => Self::Wifi,
            ETHERNET_TYPE => Self::Ethernet,
            _ => Self::Other,
        }
    }
}

/// What the pill shows. `bars` (0-4) only for Wi-Fi with a known access point.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct NetworkStatus {
    pub connectivity: Connectivity,
    pub kind: Kind,
    pub connection: Option<String>,
    pub bars: Option<u8>,
}

impl NetworkStatus {
    /// The status from NetworkManager's raw values: `Connectivity`, the primary connection's
    /// `Type` and `Id` (empty without one), and the access point's `Strength` (percent).
    pub fn from_nm(connectivity: u32, conn_type: &str, id: &str, strength: Option<u8>) -> Self {
        let kind = Kind::from_nm(conn_type);
        Self {
            connectivity: Connectivity::from_nm(connectivity),
            kind,
            connection: (kind != Kind::None && !id.is_empty()).then(|| id.to_owned()),
            bars: strength.filter(|_| kind == Kind::Wifi).map(bars),
        }
    }

    /// Worth a log line: the signal strength alone changes too often.
    fn same_route(&self, other: &Self) -> bool {
        self.connectivity == other.connectivity
            && self.kind == other.kind
            && self.connection == other.connection
    }
}

/// Signal bars from NetworkManager's strength percent, with nmcli's thresholds.
pub fn bars(strength: u8) -> u8 {
    match strength {
        81.. => 4,
        56..=80 => 3,
        31..=55 => 2,
        6..=30 => 1,
        _ => 0,
    }
}

/// The last status read, for the UI's first `network_status` call.
#[derive(Default)]
pub struct Current(Mutex<Option<NetworkStatus>>);

/// The current network status, or null without NetworkManager (the UI hides the pill).
#[tauri::command]
pub fn network_status(current: State<'_, Current>) -> Option<NetworkStatus> {
    current.0.lock().unwrap_or_else(|e| e.into_inner()).clone()
}

/// Watch NetworkManager on its own thread and keep `Current` and the UI up to date.
pub fn watch<R: Runtime>(app: &AppHandle<R>) {
    app.manage(Current::default());
    let app = app.clone();
    std::thread::spawn(move || {
        if let Err(err) = zbus::block_on(run(&app)) {
            log::info!(error = err.to_string(); "network status off: NetworkManager unavailable");
        }
    });
}

async fn run<R: Runtime>(app: &AppHandle<R>) -> zbus::Result<()> {
    let conn = Connection::system().await?;
    let rule = MatchRule::builder()
        .msg_type(MessageType::Signal)
        .sender(NM)
        .interface("org.freedesktop.DBus.Properties")
        .member("PropertiesChanged")
        .path_namespace(NM_PATH)
        .build()?;
    let mut changes = MessageStream::for_match_rule(rule, &conn, None).await?;
    // Fail here when NetworkManager isn't there at all, so the pill stays hidden.
    let mut last = Some(read(&conn).await?);
    publish(app, None, last.clone());
    while changes.next().await.is_some() {
        // NetworkManager may restart: no status until it is back, not an error.
        let now = read(&conn).await.ok();
        if now != last {
            publish(app, last.as_ref(), now.clone());
            last = now;
        }
    }
    Ok(())
}

fn publish<R: Runtime>(
    app: &AppHandle<R>,
    before: Option<&NetworkStatus>,
    now: Option<NetworkStatus>,
) {
    match (&now, before) {
        (Some(s), Some(b)) if s.same_route(b) => {}
        (Some(s), _) => log::info!(
            state = s.connectivity.as_str(),
            connection = s.connection.as_deref().unwrap_or("none");
            "network status changed"
        ),
        (None, _) => log::warn!("network status unknown: NetworkManager went away"),
    }
    *app.state::<Current>()
        .0
        .lock()
        .unwrap_or_else(|e| e.into_inner()) = now.clone();
    if let Err(err) = app.emit(EVENT, now) {
        log::error!(error = err.to_string(); "could not tell the UI about the network status");
    }
}

/// An uncached proxy: each read is fresh, and no per-object property watch is set up.
async fn proxy<'a>(
    conn: &Connection,
    path: OwnedObjectPath,
    interface: &'a str,
) -> zbus::Result<Proxy<'a>> {
    ProxyBuilder::<Proxy>::new(conn)
        .destination(NM)
        .path(path)
        .interface(interface)
        .cache_properties(CacheProperties::No)
        .build()
        .await
}

fn is_none(path: &OwnedObjectPath) -> bool {
    path.as_str() == "/"
}

async fn read(conn: &Connection) -> zbus::Result<NetworkStatus> {
    let nm = proxy(conn, OwnedObjectPath::try_from(NM_PATH)?, NM).await?;
    let connectivity: u32 = nm.get_property("Connectivity").await?;
    let primary: OwnedObjectPath = nm.get_property("PrimaryConnection").await?;
    if is_none(&primary) {
        return Ok(NetworkStatus::from_nm(connectivity, "", "", None));
    }
    let active = proxy(conn, primary, ACTIVE).await?;
    let conn_type: String = active.get_property("Type").await?;
    let id: String = active.get_property("Id").await?;
    let strength = if conn_type == WIFI_TYPE {
        wifi_strength(conn, &active).await
    } else {
        None
    };
    Ok(NetworkStatus::from_nm(
        connectivity,
        &conn_type,
        &id,
        strength,
    ))
}

/// The access point's strength; optional detail, so any failure is just "unknown".
async fn wifi_strength(conn: &Connection, active: &Proxy<'_>) -> Option<u8> {
    let devices: Vec<OwnedObjectPath> = active.get_property("Devices").await.ok()?;
    let device = devices.into_iter().next()?;
    let wireless = proxy(conn, device, WIRELESS).await.ok()?;
    let ap: OwnedObjectPath = wireless.get_property("ActiveAccessPoint").await.ok()?;
    if is_none(&ap) {
        return None;
    }
    let ap = proxy(conn, ap, ACCESS_POINT).await.ok()?;
    ap.get_property("Strength").await.ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_connectivity() {
        assert_eq!(Connectivity::from_nm(0), Connectivity::Unknown);
        assert_eq!(Connectivity::from_nm(1), Connectivity::None);
        assert_eq!(Connectivity::from_nm(2), Connectivity::Portal);
        assert_eq!(Connectivity::from_nm(3), Connectivity::Limited);
        assert_eq!(Connectivity::from_nm(4), Connectivity::Full);
        assert_eq!(Connectivity::from_nm(9), Connectivity::Unknown);
    }

    #[test]
    fn wifi_with_full_connectivity() {
        let s = NetworkStatus::from_nm(4, "802-11-wireless", "WiFi-8A34", Some(70));
        assert_eq!(s.connectivity, Connectivity::Full);
        assert_eq!(s.kind, Kind::Wifi);
        assert_eq!(s.connection.as_deref(), Some("WiFi-8A34"));
        assert_eq!(s.bars, Some(3));
    }

    #[test]
    fn ethernet_has_no_bars() {
        let s = NetworkStatus::from_nm(4, "802-3-ethernet", "Wired connection 1", Some(90));
        assert_eq!(s.kind, Kind::Ethernet);
        assert_eq!(s.bars, None);
    }

    #[test]
    fn no_primary_connection() {
        let s = NetworkStatus::from_nm(1, "", "", None);
        assert_eq!(s.connectivity, Connectivity::None);
        assert_eq!(s.kind, Kind::None);
        assert_eq!(s.connection, None);
    }

    #[test]
    fn other_connection_types() {
        assert_eq!(Kind::from_nm("vpn"), Kind::Other);
        assert_eq!(Kind::from_nm("gsm"), Kind::Other);
    }

    #[test]
    fn bars_follow_nmcli() {
        assert_eq!(bars(0), 0);
        assert_eq!(bars(5), 0);
        assert_eq!(bars(6), 1);
        assert_eq!(bars(31), 2);
        assert_eq!(bars(56), 3);
        assert_eq!(bars(80), 3);
        assert_eq!(bars(81), 4);
        assert_eq!(bars(100), 4);
    }

    #[test]
    fn signal_alone_is_the_same_route() {
        let a = NetworkStatus::from_nm(4, "802-11-wireless", "Home", Some(90));
        let b = NetworkStatus::from_nm(4, "802-11-wireless", "Home", Some(40));
        let c = NetworkStatus::from_nm(3, "802-11-wireless", "Home", Some(40));
        assert!(a.same_route(&b));
        assert!(!b.same_route(&c));
    }

    #[test]
    fn serializes_for_the_ui() {
        let s = NetworkStatus::from_nm(3, "802-11-wireless", "Home", Some(50));
        let json = serde_json::to_value(&s).unwrap();
        assert_eq!(
            json,
            serde_json::json!({
                "connectivity": "limited",
                "kind": "wifi",
                "connection": "Home",
                "bars": 2
            })
        );
    }
}
