import { useEffect, useRef } from 'react';
import { getToken } from '../authToken.js';

export default function useTelemetrySocket(handlers) {
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  useEffect(() => {
    handlersRef.current.onRefresh?.();

    let ws = null;
    let reconnectTimeout = null;
    let isUnmounted = false;

    const connectWs = () => {
      if (isUnmounted) return;
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsToken = getToken();
      const wsUrl = `${protocol}//${window.location.host}/ws/telemetry${wsToken ? `?token=${encodeURIComponent(wsToken)}` : ''}`;
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        handlersRef.current.onOpen?.();
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          handlersRef.current.onMessage?.(msg);
        } catch (err) {
          console.error('WS parse error:', err);
        }
      };

      ws.onerror = () => {
        // ws.close will trigger onclose and schedule reconnect
      };

      ws.onclose = () => {
        if (!isUnmounted) {
          reconnectTimeout = setTimeout(connectWs, 3000);
        }
      };
    };

    connectWs();

    const interval = setInterval(() => {
      handlersRef.current.onRefresh?.();
    }, 3000);

    const handleWakeOrOnline = () => {
      handlersRef.current.onRefresh?.();
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        if (ws) {
          try { ws.close(); } catch {}
        }
        if (reconnectTimeout) clearTimeout(reconnectTimeout);
        connectWs();
      }
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        handleWakeOrOnline();
        setTimeout(() => handlersRef.current.onRefresh?.(), 1200);
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    window.addEventListener('online', handleWakeOrOnline);

    return () => {
      isUnmounted = true;
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      window.removeEventListener('online', handleWakeOrOnline);
      clearInterval(interval);
      if (reconnectTimeout) clearTimeout(reconnectTimeout);
      if (ws) ws.close();
    };
  }, []);
}
