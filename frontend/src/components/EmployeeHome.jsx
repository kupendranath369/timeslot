import React, { useEffect, useRef, useState } from 'react';
import {
  Camera,
  MapPin,
  Wifi,
  WifiOff,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  Clock,
  Fingerprint,
} from 'lucide-react';
import { apiRequest } from '../api';
import {
  enqueueOfflinePunch,
  getOfflineQueue,
  syncOfflineQueue,
} from '../offlineQueue';

function haversineMeters(lat1, lng1, lat2, lng2) {
  const toRad = (d) => (d * Math.PI) / 180;
  const R = 6371000;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return Math.round(R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
}

function formatTime(dt) {
  if (!dt) return '--:--';
  return new Date(dt).toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
  });
}

export default function EmployeeHome({ user, shift, branch }) {
  const [todayData, setTodayData] = useState(null);
  const [coords, setCoords] = useState(null);
  const [geoStatus, setGeoStatus] = useState('Detecting GPS...');
  const [online, setOnline] = useState(navigator.onLine);
  const [queueCount, setQueueCount] = useState(() => getOfflineQueue().length);
  const [cameraOpen, setCameraOpen] = useState(false);
  const [selfieDataUrl, setSelfieDataUrl] = useState('');
  const [punching, setPunching] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const videoRef = useRef(null);
  const streamRef = useRef(null);

  async function loadToday() {
    try {
      const now = new Date();
      const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
      const res = await apiRequest(`/api/attendance/my-calendar?month=${month}`);
      setTodayData(res.today);
    } catch {
      // Offline fallback
    }
  }

  function detectLocation() {
    if (!navigator.geolocation) {
      setGeoStatus('GPS unavailable — using branch coords');
      if (branch) setCoords({ lat: branch.lat, lng: branch.lng });
      return;
    }
    setGeoStatus('Locating...');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({
          lat: Number(pos.coords.latitude.toFixed(6)),
          lng: Number(pos.coords.longitude.toFixed(6)),
        });
        setGeoStatus('GPS Locked');
      },
      () => {
        setGeoStatus('GPS permission denied — demo branch fallback');
        if (branch) setCoords({ lat: branch.lat, lng: branch.lng });
      },
      { enableHighAccuracy: true, timeout: 6000 }
    );
  }

  useEffect(() => {
    loadToday();
    detectLocation();

    const onOnline = async () => {
      setOnline(true);
      const res = await syncOfflineQueue();
      setQueueCount(res.remaining);
      if (res.synced > 0) {
        setFeedback({
          type: 'success',
          text: `Auto-synced ${res.synced} offline punch(es) to TimeMark server!`,
        });
        loadToday();
      }
    };
    const onOffline = () => setOnline(false);

    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      stopCamera();
    };
  }, []);

  async function startCamera() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user', width: 320, height: 240 },
      });
      streamRef.current = stream;
      setCameraOpen(true);
      setTimeout(() => {
        if (videoRef.current) videoRef.current.srcObject = stream;
      }, 100);
    } catch {
      setFeedback({
        type: 'warning',
        text: 'Camera not available on this device. You can still punch with GPS.',
      });
    }
  }

  function stopCamera() {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setCameraOpen(false);
  }

  function captureSelfie() {
    if (!videoRef.current) return '';
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 240;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(videoRef.current, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.65);
    setSelfieDataUrl(dataUrl);
    stopCamera();
    return dataUrl;
  }

  const distanceMeters =
    coords && branch
      ? haversineMeters(coords.lat, coords.lng, branch.lat, branch.lng)
      : null;
  const withinGeofence =
    distanceMeters === null || !branch
      ? true
      : distanceMeters <= (branch.geofenceRadiusMeters || 150);

  const todayPunches = todayData?.punches || [];
  const isPunchedIn = todayPunches.length % 2 === 1;

  async function handleOneTapPunch() {
    setPunching(true);
    setFeedback(null);
    let captured = selfieDataUrl;
    if (cameraOpen && !captured) {
      captured = captureSelfie();
    }

    const payload = {
      lat: coords?.lat ?? branch?.lat ?? 18.6298,
      lng: coords?.lng ?? branch?.lng ?? 73.8476,
      punchedAt: new Date().toISOString(),
      inOutState: isPunchedIn ? '1' : '0',
      selfieUrl: captured || null,
    };

    if (!navigator.onLine) {
      const q = enqueueOfflinePunch(payload);
      setQueueCount(q.length);
      setFeedback({
        type: 'warning',
        text: 'Offline detected! Punch queued locally with timestamp & GPS. Will auto-sync when online.',
      });
      setPunching(false);
      return;
    }

    try {
      const res = await apiRequest('/api/attendance/mobile-punch', {
        method: 'POST',
        body: payload,
      });
      setSelfieDataUrl('');
      setFeedback({
        type: res.withinGeofence ? 'success' : 'warning',
        text: res.withinGeofence
          ? `Punch recorded at ${formatTime(res.punch?.punchedAt)} (Inside Geofence)`
          : `Punch recorded (${res.distanceMeters}m away — flagged Outside Geofence for Manager review)`,
      });
      await loadToday();
    } catch (err) {
      // Network failure -> queue offline automatically
      const q = enqueueOfflinePunch(payload);
      setQueueCount(q.length);
      setFeedback({
        type: 'warning',
        text: `Server unreachable (${err.message}). Punch saved to offline queue.`,
      });
    } finally {
      setPunching(false);
    }
  }

  async function handleManualSync() {
    const res = await syncOfflineQueue();
    setQueueCount(res.remaining);
    if (res.synced > 0) {
      setFeedback({ type: 'success', text: `Synced ${res.synced} queued punch(es)!` });
      loadToday();
    }
  }

  const greetingHour = new Date().getHours();
  const greeting =
    greetingHour < 12 ? 'Good Morning' : greetingHour < 17 ? 'Good Afternoon' : 'Good Evening';

  return (
    <div className="space-y-4 max-w-2xl mx-auto">
      {/* Greeting & Shift Banner */}
      <div className="bg-gradient-to-r from-emerald-600 to-teal-600 rounded-2xl p-5 text-white shadow-sm">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-emerald-100 text-sm">{greeting},</p>
            <h2 className="text-2xl font-bold">{user.name}</h2>
            <p className="text-xs text-emerald-100 mt-1">
              {user.empCode} · {branch?.name || 'Main Branch'}
            </p>
          </div>
          <div className="text-right">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 text-xs font-semibold">
              <Clock className="w-3.5 h-3.5" />
              {shift ? `${shift.startTime}–${shift.endTime}` : '09:00–18:00'}
            </span>
            <p className="text-[11px] text-emerald-100 mt-1">
              {shift?.name || 'General Day Shift'}
              {shift?.isNightShift ? ' (Night)' : ''}
            </p>
          </div>
        </div>
      </div>

      {/* Offline / Connectivity & Queue Indicator */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-white border border-slate-200 rounded-xl px-4 py-2.5 text-xs">
        <div className="flex items-center gap-2">
          {online ? (
            <span className="inline-flex items-center gap-1 text-emerald-700 font-semibold">
              <Wifi className="w-4 h-4" /> Online
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 text-amber-700 font-semibold">
              <WifiOff className="w-4 h-4" /> Offline Mode
            </span>
          )}
          <span className="text-slate-300">|</span>
          <span className="inline-flex items-center gap-1 text-slate-600">
            <MapPin className="w-3.5 h-3.5 text-emerald-600" />
            {distanceMeters !== null
              ? `${distanceMeters}m from ${branch?.name} (${
                  withinGeofence ? 'Inside Geofence' : 'Outside Geofence'
                })`
              : geoStatus}
          </span>
        </div>

        {queueCount > 0 && (
          <button
            onClick={handleManualSync}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-100 text-amber-800 font-semibold hover:bg-amber-200"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Sync {queueCount} Queued
          </button>
        )}
      </div>

      {feedback && (
        <div
          className={`p-3.5 rounded-xl border text-sm flex items-start gap-2.5 ${
            feedback.type === 'success'
              ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
              : 'bg-amber-50 border-amber-200 text-amber-800'
          }`}
        >
          {feedback.type === 'success' ? (
            <CheckCircle2 className="w-5 h-5 shrink-0 mt-0.5" />
          ) : (
            <AlertTriangle className="w-5 h-5 shrink-0 mt-0.5" />
          )}
          <span>{feedback.text}</span>
        </div>
      )}

      {/* 1-Tap Punch Card */}
      <div className="bg-white border border-slate-200 rounded-2xl p-6 text-center shadow-sm space-y-5">
        {cameraOpen && (
          <div className="relative max-w-xs mx-auto rounded-xl overflow-hidden border-2 border-emerald-500 bg-black">
            <video ref={videoRef} autoPlay playsInline muted className="w-full h-48 object-cover" />
            <button
              type="button"
              onClick={captureSelfie}
              className="absolute bottom-2 left-1/2 -translate-x-1/2 px-3 py-1 bg-emerald-600 text-white text-xs font-semibold rounded-full shadow"
            >
              Capture Selfie
            </button>
          </div>
        )}

        {selfieDataUrl && !cameraOpen && (
          <div className="flex flex-col items-center gap-1">
            <img
              src={selfieDataUrl}
              alt="Selfie preview"
              className="w-24 h-24 rounded-full object-cover border-2 border-emerald-500"
            />
            <span className="text-xs text-emerald-700 font-medium">Selfie ready</span>
          </div>
        )}

        <div className="flex justify-center">
          <button
            type="button"
            disabled={punching}
            onClick={handleOneTapPunch}
            className={`w-44 h-44 rounded-full shadow-lg flex flex-col items-center justify-center gap-2 text-white font-bold transition transform active:scale-95 ${
              isPunchedIn
                ? 'bg-gradient-to-br from-rose-500 to-red-600 hover:from-rose-600 hover:to-red-700'
                : 'bg-gradient-to-br from-emerald-500 to-teal-600 hover:from-emerald-600 hover:to-teal-700'
            }`}
          >
            <Fingerprint className="w-12 h-12" />
            <span className="text-lg">
              {punching ? 'Marking...' : isPunchedIn ? 'PUNCH OUT' : 'PUNCH IN'}
            </span>
            <span className="text-[11px] font-normal opacity-90">
              {new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
            </span>
          </button>
        </div>

        <div className="flex items-center justify-center gap-3">
          <button
            type="button"
            onClick={cameraOpen ? stopCamera : startCamera}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <Camera className="w-4 h-4 text-emerald-600" />
            {cameraOpen ? 'Close Camera' : 'Add Selfie'}
          </button>
          <button
            type="button"
            onClick={detectLocation}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <MapPin className="w-4 h-4 text-emerald-600" />
            Refresh GPS
          </button>
        </div>
      </div>

      {/* Today's Summary */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-slate-800 text-sm">Today&apos;s Punches</h3>
          <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700">
            {todayData?.record?.status || 'NOT PUNCHED'}
          </span>
        </div>

        <div className="grid grid-cols-3 gap-2 mb-3 text-center">
          <div className="p-2.5 rounded-xl bg-slate-50">
            <p className="text-[11px] text-slate-500">First In</p>
            <p className="text-sm font-bold text-slate-800">
              {formatTime(todayData?.record?.firstIn)}
            </p>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50">
            <p className="text-[11px] text-slate-500">Last Out</p>
            <p className="text-sm font-bold text-slate-800">
              {formatTime(todayData?.record?.lastOut)}
            </p>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-50">
            <p className="text-[11px] text-slate-500">Worked</p>
            <p className="text-sm font-bold text-slate-800">
              {todayData?.record?.workedMinutes
                ? `${(todayData.record.workedMinutes / 60).toFixed(1)}h`
                : '--'}
            </p>
          </div>
        </div>

        {todayPunches.length === 0 ? (
          <p className="text-xs text-slate-500 text-center py-2">
            No punches recorded yet today. Tap the button above to mark attendance.
          </p>
        ) : (
          <div className="space-y-1.5">
            {todayPunches.map((p) => (
              <div
                key={p._id}
                className="flex items-center justify-between text-xs px-3 py-2 rounded-lg bg-slate-50"
              >
                <span className="font-mono font-semibold text-slate-800">
                  {formatTime(p.punchedAt)}
                </span>
                <span className="text-slate-500">{p.source.replace('_', ' ')}</span>
                <span
                  className={`font-semibold ${
                    p.geo?.withinGeofence === false ? 'text-amber-600' : 'text-emerald-600'
                  }`}
                >
                  {p.geo?.withinGeofence === false ? 'Outside Geofence' : 'Verified'}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
