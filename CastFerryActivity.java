package org.castferry.tv;
import android.app.*;
import android.content.SharedPreferences;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.media.*;
import android.net.Uri;
import android.os.*;
import android.text.TextUtils;
import android.util.Log;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.JSONObject;

public class CastFerryActivity extends Activity {
  final ScheduledExecutorService io = Executors.newSingleThreadScheduledExecutor();
  final ScheduledExecutorService discovery = Executors.newSingleThreadScheduledExecutor();
  final Handler ui = new Handler(Looper.getMainLooper());
  final Map<String, String> hosts = new LinkedHashMap<>();
  final Map<String, Long> seen = new HashMap<>();
  SharedPreferences prefs;
  volatile String base = "";
  volatile boolean active;
  int generation = -1, failures, duration, position, offset, pending = -1, volume = 100;
  boolean paused, prepared, loading, frame, buffering, online, muted;
  float speed = 1;
  JSONObject latest = new JSONObject();
  MediaPlayer player;
  VideoView video;
  FrameLayout box;
  LinearLayout panel, bar;
  TextView home, title, detail, foot, metrics, name, play, progress, rate, stats, volumeView,
      spinner, info;
  ProgressBar track;
  long lastAdvance;
  static final int MINT = 0xff74efd1, WHITE = 0xfff1f7fc, BLUE = 0xffa1bcd1, DARK = 0xff102538;
  int dp(int n) {
    return Math.round(n * getResources().getDisplayMetrics().density);
  }
  GradientDrawable bg(int color, int rad) {
    GradientDrawable d = new GradientDrawable();
    d.setColor(color);
    d.setCornerRadius(dp(rad));
    return d;
  }
  LinearLayout stack(boolean vertical) {
    LinearLayout l = new LinearLayout(this);
    l.setOrientation(vertical ? 1 : 0);
    l.setGravity(Gravity.CENTER_VERTICAL);
    return l;
  }
  TextView label(LinearLayout l, String text, int size, int color, int gap) {
    TextView v = new TextView(this);
    v.setText(text);
    v.setTextSize(size);
    v.setTextColor(color);
    v.setSingleLine();
    v.setEllipsize(TextUtils.TruncateAt.END);
    LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
    p.topMargin = dp(gap);
    l.addView(v, p);
    return v;
  }
  TextView button(LinearLayout l, String str, Runnable fn) {
    TextView v = new TextView(this);
    v.setText(str);
    v.setTextSize(15);
    v.setGravity(Gravity.CENTER);
    v.setSingleLine();
    v.setEllipsize(TextUtils.TruncateAt.END);
    v.setFocusable(true);
    v.setFocusableInTouchMode(true);
    v.setClickable(true);
    v.setTextColor(WHITE);
    v.setPadding(dp(10), 0, dp(10), 0);
    v.setBackground(bg(0xff20394c, 9));
    v.setOnClickListener(x -> {
      linger();
      fn.run();
    });
    v.setOnFocusChangeListener((x, f) -> {
      v.setBackground(bg(f ? MINT : 0xff20394c, 9));
      v.setTextColor(f ? DARK : WHITE);
      if (f)
        linger();
    });
    boolean vertical = l.getOrientation() == 1;
    LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(vertical ? -1 : -2, dp(42));
    if (vertical)
      p.topMargin = dp(5);
    else
      p.rightMargin = dp(8);
    l.addView(v, p);
    return v;
  }
  void toast(String s) {
    Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
  }
  void layout() {
    box = new FrameLayout(this);
    box.setBackgroundColor(Color.BLACK);
    video = new VideoView(this);
    video.setVisibility(View.GONE);
    video.setFocusable(false);
    video.setFocusableInTouchMode(false);
    box.addView(video, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
    panel = stack(true);
    panel.setBackground(new GradientDrawable(
        GradientDrawable.Orientation.TL_BR, new int[] {0xff153c4d, 0xff0a1a2b, 0xff07111d}));
    panel.setPadding(dp(54), 0, dp(48), 0);
    box.addView(panel, new FrameLayout.LayoutParams(-1, -1));
    label(panel, "▶    C A S T F E R R Y     /     家庭影院", 15, MINT, 0);
    title = label(panel, "正在寻找服务端", 35, WHITE, 22);
    title.setTypeface(Typeface.DEFAULT_BOLD);
    detail = label(panel, "请让电视和 NAS 连接到同一局域网", 17, BLUE, 8);
    foot = label(panel, "自动发现中 …", 14, MINT, 22);
    metrics = label(panel, "", 16, WHITE, 12);
    info = label(panel, "", 14, BLUE, 8);
    LinearLayout row = stack(false);
    panel.addView(row);
    row.setPadding(0, dp(28), 0, 0);
    home = button(row, "切换服务端", this::servers);
    button(row, "输出与性能", this::options);
    button(row, "本机解码能力", this::capabilities);
    button(row, "修改名称", this::rename);
    spinner = new TextView(this);
    spinner.setTextColor(WHITE);
    spinner.setTextSize(16);
    spinner.setPadding(dp(20), dp(10), dp(20), dp(10));
    spinner.setBackground(bg(0xcc102538, 12));
    spinner.setVisibility(View.GONE);
    box.addView(spinner, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
    bar = stack(true);
    bar.setPadding(dp(34), dp(55), dp(30), dp(22));
    bar.setBackground(new GradientDrawable(
        GradientDrawable.Orientation.TOP_BOTTOM, new int[] {0x00051019, 0xe2061424, 0xfc06121f}));
    box.addView(bar, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
    name = label(bar, "", 21, WHITE, 0);
    name.setTypeface(Typeface.DEFAULT_BOLD);
    stats = label(bar, "", 14, BLUE, 6);
    progress = label(bar, "", 14, MINT, 7);
    track = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
    track.setProgressTintList(android.content.res.ColorStateList.valueOf(MINT));
    track.setSecondaryProgressTintList(android.content.res.ColorStateList.valueOf(0xff577788));
    bar.addView(track, new LinearLayout.LayoutParams(-1, dp(16)));
    LinearLayout keys = stack(false);
    bar.addView(keys);
    play = button(keys, "暂停", this::toggle);
    button(keys, "进度", this::jump);
    rate = button(keys, "1.0×", this::speeds);
    volumeView = button(keys, "音量 100", this::volumes);
    button(keys, "状态", this::status);
    button(keys, "输出", this::options);
    button(keys, "服务端", this::servers);
    button(keys, "停止", () -> command("Stop", ""));
    bar.setVisibility(View.GONE);
    setContentView(box);
    home.requestFocus();
  }
  final Runnable hide = () -> {
    if (!paused && pending < 0)
      bar.setVisibility(View.GONE);
  };
  void linger() {
    ui.removeCallbacks(hide);
    ui.postDelayed(hide, 6500);
  }
  void show() {
    if (generation < 0)
      return;
    if (bar.getVisibility() != View.VISIBLE) {
      bar.setVisibility(View.VISIBLE);
      play.requestFocus();
    }
    linger();
  }
  void toggle() {
    command(paused ? "Play" : "Pause", "");
    show();
  }
  void setSpeed() {
    if (!prepared || paused)
      return;
    try {
      player.setPlaybackParams(player.getPlaybackParams().setSpeed(speed).setPitch(1f));
      speed = player.getPlaybackParams().getSpeed();
      Log.i("CastFerryTV", "playback speed " + speed);
    } catch (Exception e) {
      speed = 1;
      toast("本机播放器不支持此倍速");
    }
    rate.setText(speed + "×");
  }
  @Override
  public void onCreate(Bundle b) {
    super.onCreate(b);
    prefs = getSharedPreferences("castferry", 0);
    base = prefs.getString("host", "");
    for (String h : prefs.getStringSet("hosts", Collections.emptySet()))
      hosts.put(h, prefs.getString(h, h));
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    layout();
    video.setOnPreparedListener(mp -> {
      player = mp;
      prepared = true;
      mp.setOnInfoListener((m, what, extra) -> {
        if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START) {
          frame = true;
          buffering = false;
          panel.setVisibility(View.GONE);
          Log.i("CastFerryTV", "first frame " + m.getVideoWidth() + "x" + m.getVideoHeight());
          show();
        }
        if (what == MediaPlayer.MEDIA_INFO_BUFFERING_START)
          buffering = true;
        if (what == MediaPlayer.MEDIA_INFO_BUFFERING_END)
          buffering = false;
        return false;
      });
      if (!paused) {
        video.start();
        setSpeed();
      }
    });
    video.setOnErrorListener((m, a, b2) -> {
      Log.e("CastFerryTV", "player error " + a + " " + b2);
      reset();
      title.setText("播放失败，正在重试");
      return true;
    });
    video.setOnCompletionListener(m -> {
      if (player == m) {
        command("Stop", "");
        reset();
      }
    });
    io.scheduleWithFixedDelay(this::tick, 0, 720, TimeUnit.MILLISECONDS);
    discovery.scheduleWithFixedDelay(this::discover, 0, 9, TimeUnit.SECONDS);
  }
  void discover() {
    if (!active)
      return;
    try (DatagramSocket s = new DatagramSocket()) {
      s.setBroadcast(true);
      s.setSoTimeout(850);
      byte[] msg = "CASTFERRY/1".getBytes("UTF-8");
      for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces()))
        for (InterfaceAddress a : ni.getInterfaceAddresses())
          if (a.getBroadcast() != null)
            try {
              s.send(new DatagramPacket(msg, msg.length, a.getBroadcast(), 18766));
            } catch (IOException ignored) {
            }
      long end = SystemClock.elapsedRealtime() + 1400;
      while (SystemClock.elapsedRealtime() < end) {
        DatagramPacket p = new DatagramPacket(new byte[96], 96);
        s.receive(p);
        if (!p.getAddress().isSiteLocalAddress()
            || !new String(p.getData(), 0, p.getLength(), "UTF-8").equals("CASTFERRY/1 18765"))
          continue;
        String addr = "http://" + p.getAddress().getHostAddress() + ":18765";
        io.execute(() -> probe(addr, false));
      }
    } catch (Exception ignored) {
    }
  }
  String request(String url, String data) throws Exception {
    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
    c.setConnectTimeout(1600);
    c.setReadTimeout(2100);
    c.setInstanceFollowRedirects(false);
    try {
      if (data != null) {
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/json");
        try (OutputStream out = c.getOutputStream()) {
          out.write(data.getBytes("UTF-8"));
        }
      }
      try (BufferedReader r =
               new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"))) {
        return r.readLine();
      }
    } finally {
      c.disconnect();
    }
  }
  void remember(String addr, String n) {
    seen.put(addr, SystemClock.elapsedRealtime());
    if (!n.equals(hosts.get(addr))) {
      hosts.put(addr, n);
      prefs.edit().putStringSet("hosts", new HashSet<>(hosts.keySet())).putString(addr, n).apply();
    }
  }
  void choose(String addr) {
    if (!base.equals(addr)) {
      reset();
      latest = new JSONObject();
      online = false;
    }
    base = addr;
    failures = 0;
    prefs.edit().putString("host", addr).apply();
    if (active)
      io.execute(this::tick);
  }
  void probe(String addr, boolean manual) {
    try {
      JSONObject j = read(addr);
      runOnUiThread(() -> {
        remember(addr, j.optString("name"));
        if (manual || base.isEmpty())
          choose(addr);
      });
    } catch (Exception e) {
      if (manual)
        runOnUiThread(() -> toast("未找到可用的 CastFerry 服务"));
    }
  }
  JSONObject read(String addr) throws Exception {
    JSONObject j = new JSONObject(request(addr + "/status", null));
    if (!"CastFerry".equals(j.optString("app")))
      throw new IOException();
    return j;
  }
  void tick() {
    String addr = base;
    if (!active || addr.isEmpty())
      return;
    try {
      JSONObject j = read(addr);
      runOnUiThread(() -> {
        if (!active || !addr.equals(base))
          return;
        failures = 0;
        online = true;
        latest = j;
        remember(addr, j.optString("name"));
        render(j);
      });
    } catch (Exception e) {
      runOnUiThread(() -> {
        if (addr.equals(base) && ++failures >= 3) {
          reset();
          online = false;
          title.setText("服务端离线");
          detail.setText("正在重连，可切换其他服务端");
          foot.setText(addr);
          metrics.setText("");
          info.setText("");
        }
      });
    }
  }
  void command(String a, String arg) {
    int id = generation;
    String addr = base;
    int pos = prepared ? Math.max(0, video.getCurrentPosition() / 1000) : -1;
    io.execute(() -> {
      try {
        JSONObject o = new JSONObject().put("id", id);
        if (pos >= 0)
          o.put("position", pos);
        if (!a.isEmpty())
          o.put("action", a).put("arg", arg);
        request(addr + "/tv", o.toString());
      } catch (Exception e) {
        if (!a.isEmpty())
          runOnUiThread(() -> toast("控制请求失败"));
      }
    });
  }
  void reset() {
    ui.removeCallbacks(commitSeek);
    player = null;
    if (generation != -1)
      video.stopPlayback();
    video.setVisibility(View.GONE);
    generation = -1;
    pending = -1;
    loading = prepared = frame = paused = buffering = false;
    panel.setVisibility(View.VISIBLE);
    spinner.setVisibility(View.GONE);
    bar.setVisibility(View.GONE);
    home.requestFocus();
  }
  static String time(int t) {
    return String.format(Locale.US, "%02d:%02d:%02d", t / 3600, t / 60 % 60, t % 60);
  }
  static JSONObject obj(JSONObject j, String k) {
    JSONObject r = j.optJSONObject(k);
    return r == null ? new JSONObject() : r;
  }
  String val(JSONObject j, String k, String unit) {
    return j.isNull(k) ? "—" : j.optString(k) + unit;
  }
  String data() {
    JSONObject sys = obj(latest, "stats"), ff = obj(latest, "ffmpeg");
    return "CPU  " + val(sys, "cpu", "%") + "     核显视频  " + val(sys, "gpu", "%") + "     容器  "
        + val(sys, "ram", " MB") + "     处理  " + ff.optString("speed", "—");
  }
  String config(JSONObject c) {
    return c.optString("codec").toUpperCase() + "  ·  " + c.optInt("height") + "p  ·  "
        + c.optInt("fps") + " fps  ·  " + c.optInt("rate") + " Mbps  ·  AAC " + c.optInt("audio")
        + " kbps";
  }
  void render(JSONObject j) {
    int id = j.optInt("id");
    String state = j.optString("state");
    if (id != generation && generation != -1)
      reset();
    foot.setText("●   已连接     " + base.substring(7));
    metrics.setText(data());
    info.setText("输出上限    " + config(obj(j, "settings")));
    if (state.equals("STOPPED")) {
      if (generation != -1)
        reset();
      speed = 1;
      rate.setText("1.0×");
      title.setText(j.optString("name"));
      detail.setText(j.optString("message").isEmpty() ? "在手机视频里点「投屏」，选择上方设备名称"
                                                      : j.optString("message"));
      return;
    }
    generation = id;
    duration = j.optInt("duration");
    offset = j.optInt("offset");
    title.setText(j.optString("media", "正在准备播放"));
    detail.setText(j.optString("mode") + "    ·    正在准备画面");
    boolean was = paused;
    paused = state.startsWith("PAUSED");
    if (!state.equals("TRANSITIONING") && !loading) {
      loading = true;
      lastAdvance = SystemClock.elapsedRealtime();
      video.setVisibility(View.VISIBLE);
      video.setVideoURI(Uri.parse(base + "/" + id + "/index.m3u8"));
    }
    volume = j.optInt("level", 100);
    muted = j.optBoolean("muted");
    int pos = j.optInt("position");
    if (prepared) {
      float vol = j.optInt("volume", 100) / 100f;
      player.setVolume(vol, vol);
      if (paused && (!was || video.isPlaying()))
        video.pause();
      if (!paused && (was || !video.isPlaying()) && (was || !buffering)) {
        video.start();
        if (was)
          setSpeed();
      }
      pos = offset + Math.max(0, video.getCurrentPosition() / 1000);
      command("", "");
    }
    if (paused || pos != position)
      lastAdvance = SystemClock.elapsedRealtime();
    position = pos;
    int end = offset + j.optInt("ready");
    boolean wait =
        frame && !paused && (buffering || SystemClock.elapsedRealtime() - lastAdvance > 3200);
    spinner.setVisibility(wait ? View.VISIBLE : View.GONE);
    spinner.setText("正在缓冲   ·   服务端余量 " + Math.max(0, end - position) + " 秒");
    if (was != paused)
      show();
    play.setText(paused ? "▶  继续" : "Ⅱ  暂停");
    volumeView.setText(muted ? "已静音" : "音量 " + volume);
    name.setText(j.optString("media") + "     /     " + j.optString("name"));
    stats.setText((prepared ? video.getWidth() > 0
                              ? player.getVideoWidth() + "×" + player.getVideoHeight() + "    "
                              : ""
                            : "")
        + data());
    int at = pending < 0 ? position : pending;
    track.setMax(duration > 0 ? duration : Math.max(1, end));
    track.setProgress(at);
    track.setSecondaryProgress(end);
    progress.setText((pending >= 0    ? "跳至  "
                             : paused ? "已暂停   "
                             : wait   ? "缓冲中   "
                                      : "")
        + time(at) + "   /   " + (duration > 0 ? time(duration) : "直播") + "      已生成 "
        + time(end) + "     余量 " + Math.max(0, end - position) + " 秒     "
        + (j.optBoolean("hold") ? "缓存已足" : "") + "    左右快进退  ·  上键查看状态");
  }

  interface Pick {
    void accept(int i);
  }
  interface Edit {
    void accept(String s);
  }
  void list(String header, String[] entries, Pick pick) {
    new AlertDialog.Builder(this)
        .setTitle(header)
        .setItems(entries, (d, i) -> pick.accept(i))
        .show();
  }
  void edit(String label, String value, Edit done) {
    EditText e = new EditText(this);
    e.setSingleLine();
    e.setText(value);
    e.selectAll();
    new AlertDialog.Builder(this)
        .setTitle(label)
        .setView(e)
        .setPositiveButton("确定", (d, i) -> done.accept(e.getText().toString().trim()))
        .setNegativeButton("取消", null)
        .show();
  }
  void servers() {
    List<String> keys = new ArrayList<>(hosts.keySet()), names = new ArrayList<>();
    for (String h : keys)
      names.add((h.equals(base) ? "✓  " : "") + hosts.get(h) + "   " + h.substring(7)
          + (SystemClock.elapsedRealtime() - seen.getOrDefault(h, -99999L) < 24000 ? "   在线"
                                                                                   : "   已保存"));
    names.add("＋   手动添加 IP");
    names.add("重新搜索");
    names.add("移除已保存的服务端");
    list("服务端   ·   当前只接收选中服务的画面", names.toArray(new String[0]), i -> {
      if (i < keys.size()) {
        String addr = keys.get(i);
        io.execute(() -> probe(addr, true));
      } else if (i == keys.size())
        edit("局域网 IPv4 地址", "", v -> {
          try {
            if (!v.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")
                || !InetAddress.getByName(v).isSiteLocalAddress())
              throw new Exception();
            io.execute(() -> probe("http://" + v + ":18765", true));
          } catch (Exception e) {
            toast("请输入有效的内网 IPv4 地址");
          }
        });
      else if (i == keys.size() + 1) {
        discovery.execute(this::discover);
        ui.postDelayed(this::servers, 1700);
      } else
        list("移除记录   ·   在线设备仍会被发现", keys.toArray(new String[0]), idx -> {
          String addr = keys.get(idx);
          hosts.remove(addr);
          seen.remove(addr);
          prefs.edit().remove(addr).putStringSet("hosts", new HashSet<>(hosts.keySet())).apply();
          if (base.equals(addr)) {
            base = "";
            prefs.edit().remove("host").apply();
            reset();
            online = false;
            title.setText("正在搜索服务端");
          }
        });
    });
  }
  void submit(String key, Object value) {
    String addr = base;
    JSONObject cfg;
    try {
      cfg = new JSONObject(latest.getJSONObject("settings").toString()).put(key, value);
    } catch (Exception e) {
      toast("请先连接新版服务端");
      return;
    }
    io.execute(() -> {
      try {
        JSONObject saved = new JSONObject(request(addr + "/settings", cfg.toString()));
        runOnUiThread(() -> {
          if (!addr.equals(base))
            return;
          try {
            latest.put("settings", saved);
          } catch (Exception ignored) {
          }
          remember(addr, saved.optString("name"));
          toast(
              key.equals("name") ? "名称已保存，请刷新手机设备列表" : "已保存，下次播放或跳转生效");
          if (!key.equals("name"))
            options();
        });
      } catch (Exception e) {
        runOnUiThread(() -> toast("保存失败，请检查电视授权地址和设置值"));
      }
    });
  }
  void rename() {
    if (!online) {
      toast("请先连接服务端");
      return;
    }
    edit("服务端与投屏名称   ·   1 至 32 个字符", latest.optString("name"), v -> submit("name", v));
  }
  boolean supports(String codec, int height, int fps, int mbps) {
    int width = height == 1080 ? 1920 : height == 720 ? 1280 : 854;
    String mime = codec.equals("h264") ? "video/avc" : "video/hevc";
    for (MediaCodecInfo c : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
      if (c.isEncoder())
        continue;
      if (Build.VERSION.SDK_INT >= 29 ? !c.isHardwareAccelerated()
                                      : c.getName().startsWith("OMX.google"))
        continue;
      try {
        MediaCodecInfo.VideoCapabilities v = c.getCapabilitiesForType(mime).getVideoCapabilities();
        if (v.areSizeAndRateSupported(width, height, fps)
            && v.getBitrateRange().contains(mbps * 1000000))
          return true;
      } catch (Exception ignored) {
      }
    }
    return false;
  }
  void capabilities() {
    StringBuilder msg = new StringBuilder("本机硬件解码器声明值，实际流畅度取决于片源。\n");
    for (MediaCodecInfo c : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
      if (c.isEncoder()
          || (Build.VERSION.SDK_INT >= 29 ? !c.isHardwareAccelerated()
                                          : c.getName().startsWith("OMX.google")))
        continue;
      for (String t : c.getSupportedTypes())
        if (t.startsWith("video/"))
          try {
            MediaCodecInfo.VideoCapabilities v = c.getCapabilitiesForType(t).getVideoCapabilities();
            int w = v.getSupportedWidths().getUpper(), h = v.getSupportedHeightsFor(w).getUpper();
            msg.append("\n")
                .append(t.substring(6).toUpperCase().replace("X-VND.ON2.", ""))
                .append("     ")
                .append(w)
                .append("×")
                .append(h)
                .append("   ·   ")
                .append(v.areSizeAndRateSupported(1920, 1080, 60)   ? "1080p60"
                        : v.areSizeAndRateSupported(1920, 1080, 30) ? "1080p30"
                                                                    : "按片源")
                .append("   ·   ")
                .append(v.getBitrateRange().getUpper() / 1000000)
                .append(" Mbps");
          } catch (Exception ignored) {
          }
    }
    new AlertDialog.Builder(this)
        .setTitle(Build.MODEL + "   /   Android " + Build.VERSION.RELEASE)
        .setMessage(msg)
        .setPositiveButton("关闭", null)
        .show();
  }
  void options() {
    JSONObject c = obj(latest, "settings");
    if (!online || c.length() == 0) {
      toast("请先连接新版服务端");
      return;
    }
    int n = obj(latest, "stats").optInt("cores", c.optInt("cores"));
    String[] labels = {"视频编码", "最大分辨率", "目标码率 Mbps", "最高帧率", "音频 AAC kbps",
        "FFmpeg CPU 核数上限", "兼容视频直通", "允许 CPU 编码回退"};
    String[] keys = {"codec", "height", "rate", "fps", "audio", "cores", "copy", "fallback"};
    Object[][] choices = {{"h264", "hevc"}, {480, 720, 1080},
        {2, 4, 6, 8, 10, 12, 16, 20, 24, 30, 40}, {24, 25, 30, 50, 60}, {96, 128, 192, 256},
        new Object[n], {true, false}, {true, false}};
    for (int i = 0; i < n; i++) choices[5][i] = i + 1;
    List<String> items = new ArrayList<>();
    for (int i = 0; i < keys.length; i++) items.add(labels[i] + "     " + fmt(c.opt(keys[i])));
    items.add("本机解码能力");
    items.add("修改服务端名称");
    items.add("从当前进度重新应用输出配置");
    list("输出与性能   ·   选择后保存到 " + latest.optString("name"), items.toArray(new String[0]),
        i -> {
          if (i == 8) {
            capabilities();
            return;
          }
          if (i == 9) {
            rename();
            return;
          }
          if (i == 10) {
            if (generation >= 0 && duration > 0)
              command("Seek", time(position));
            else
              toast("请在点播时使用");
            return;
          }
          String k = keys[i];
          List<Object> values = new ArrayList<>();
          List<String> strs = new ArrayList<>();
          for (Object v : choices[i]) {
            if (i < 4
                && !supports(i == 0 ? v.toString() : c.optString("codec"),
                    i == 1 ? (int) v : c.optInt("height"), i == 3 ? (int) v : c.optInt("fps"),
                    i == 2 ? (int) v : c.optInt("rate")))
              continue;
            values.add(v);
            strs.add((v.equals(c.opt(k)) ? "✓    " : "") + fmt(v));
          }
          if (values.isEmpty()) {
            toast("本机未报告该组合的硬解支持");
            return;
          }
          list(labels[i] + (i < 4 ? "   ·   已按本机硬解能力筛选" : ""),
              strs.toArray(new String[0]), idx -> submit(k, values.get(idx)));
        });
  }
  String fmt(Object v) {
    return v instanceof Boolean ? ((boolean) v ? "开启" : "关闭") : String.valueOf(v).toUpperCase();
  }
  void status() {
    TextView text = new TextView(this);
    text.setTextSize(16);
    text.setTextColor(WHITE);
    text.setPadding(dp(24), dp(12), dp(24), dp(12));
    AlertDialog d = new AlertDialog.Builder(this)
                        .setTitle("实时状态   /   " + latest.optString("name"))
                        .setView(text)
                        .setPositiveButton("关闭", null)
                        .show();
    new Runnable() {
      public void run() {
        if (!d.isShowing() || !active)
          return;
        JSONObject ff = obj(latest, "ffmpeg");
        String decoder = "";
        if (prepared)
          try {
            android.os.PersistableBundle m = player.getMetrics();
            int frames = m.getInt(MediaPlayer.MetricsConstants.FRAMES, -1),
                drops = m.getInt(MediaPlayer.MetricsConstants.FRAMES_DROPPED, -1);
            decoder = player.getVideoWidth() + "×" + player.getVideoHeight() + "    "
                + (frames < 0 ? "" : frames + " 帧   丢帧 " + (drops < 0 ? "—" : drops));
          } catch (Exception ignored) {
          }
        text.setText(base + "\n\n" + data() + "\n" + latest.optString("mode") + "\n当前配置    "
            + config(obj(latest, "current")) + "\nFFmpeg    " + ff.optString("fps", "—")
            + " fps     丢帧 " + ff.optString("drop_frames", "—") + "     "
            + (latest.optBoolean("hold") ? "已预缓冲，限速中" : "") + "\n电视端    " + decoder
            + "    " + speed + "×\n服务端领先    "
            + Math.max(0, latest.optInt("ready") + offset - position) + " 秒     "
            + (buffering     ? "播放器缓冲中"
                    : paused ? "已暂停"
                             : ""));
        ui.postDelayed(this, 900);
      }
    }.run();
  }
  void speeds() {
    float[] rates = {.5f, .75f, 1, 1.25f, 1.5f, 1.75f, 2};
    String[] names = new String[rates.length];
    for (int i = 0; i < rates.length; i++)
      names[i] = (speed == rates[i] ? "✓   " : "") + rates[i] + "×";
    list("播放倍速", names, i -> {
      speed = rates[i];
      rate.setText(speed + "×");
      setSpeed();
      show();
    });
  }
  void volumes() {
    list("播放器音量   ·   " + volume + "%",
        new String[] {muted ? "取消静音" : "静音", "20%", "40%", "60%", "80%", "100%"}, i -> {
          if (i == 0)
            command("Mute", "");
          else
            command("Volume", "" + i * 20);
        });
  }
  void jump() {
    if (duration <= 0) {
      toast("直播没有可用的进度信息");
      return;
    }
    LinearLayout l = stack(true);
    l.setPadding(dp(24), 0, dp(24), 0);
    TextView t = label(l, time(position) + "   /   " + time(duration), 18, WHITE, 12);
    SeekBar s = new SeekBar(this);
    s.setMax(duration - 1);
    s.setProgress(position);
    s.setKeyProgressIncrement(Math.max(1, duration / 100));
    l.addView(s, new LinearLayout.LayoutParams(-1, dp(54)));
    s.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
      public void onProgressChanged(SeekBar b, int p, boolean u) {
        t.setText(time(p) + "   /   " + time(duration));
      }
      public void onStartTrackingTouch(SeekBar b) {}
      public void onStopTrackingTouch(SeekBar b) {}
    });
    AlertDialog d = new AlertDialog.Builder(this)
                        .setTitle("左右选择播放位置")
                        .setView(l)
                        .setPositiveButton("跳转", (x, i) -> command("Seek", time(s.getProgress())))
                        .setNegativeButton("取消", null)
                        .show();
    s.requestFocus();
    s.setOnKeyListener((v, k, e) -> {
      if ((k == 23 || k == 66) && e.getAction() == 0) {
        command("Seek", time(s.getProgress()));
        d.dismiss();
        return true;
      }
      return false;
    });
  }
  final Runnable commitSeek = () -> {
    if (pending >= 0) {
      command("Seek", time(pending));
      pending = -1;
      linger();
    }
  };
  boolean seeking;
  @Override
  public boolean dispatchKeyEvent(KeyEvent e) {
    int k = e.getKeyCode();
    if (e.getAction() == 1 && (k == 21 || k == 22)) {
      seeking = false;
      return super.dispatchKeyEvent(e);
    }
    if (generation != -1 && e.getAction() == 0) {
      boolean up = bar.getVisibility() == View.VISIBLE;
      if (k == 4) {
        if (up) {
          bar.setVisibility(View.GONE);
          pending = -1;
          ui.removeCallbacks(commitSeek);
        } else if (!frame)
          command("Stop", "");
        else
          show();
        return true;
      }
      if (k == 19 || k == 82) {
        if (up || frame)
          status();
        else
          options();
        return true;
      }
      if (k == 20 && frame) {
        show();
        return true;
      }
      if (k == 85 || k == 126 || k == 127 || (!up && (k == 23 || k == 66))) {
        if (e.getRepeatCount() == 0) {
          if (k == 126 || k == 127)
            command(k == 126 ? "Play" : "Pause", "");
          else
            toggle();
        }
        return true;
      }
      if (k == 86) {
        command("Stop", "");
        return true;
      }
      if (k == 24 || k == 25 || k == 164) {
        if (k == 164)
          command("Mute", "");
        else {
          volume = Math.max(0, Math.min(100, volume + (k == 24 ? 5 : -5)));
          command("Volume", "" + volume);
        }
        show();
        return true;
      }
      if (((k == 21 || k == 22) && (!up || seeking)) || k == 89 || k == 90) {
        if (duration <= 0)
          return true;
        seeking = true;
        pending = Math.min(duration - 1,
            Math.max(0,
                (pending < 0 ? position : pending)
                    + (k == 21 || k == 89 ? -1 : 1) * (e.getRepeatCount() > 4 ? 30 : 10)));
        show();
        progress.setText("跳至   " + time(pending) + "   /   " + time(duration));
        track.setProgress(pending);
        ui.removeCallbacks(commitSeek);
        ui.postDelayed(commitSeek, 750);
        return true;
      }
      if (up)
        linger();
    }
    return super.dispatchKeyEvent(e);
  }
  @Override
  protected void onStart() {
    super.onStart();
    active = true;
  }
  @Override
  protected void onStop() {
    active = false;
    reset();
    super.onStop();
  }
  @Override
  protected void onDestroy() {
    ui.removeCallbacksAndMessages(null);
    io.shutdownNow();
    discovery.shutdownNow();
    super.onDestroy();
  }
}
