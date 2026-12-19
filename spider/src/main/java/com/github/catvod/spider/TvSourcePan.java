package com.github.catvod.spider;

import android.content.Context;
import android.util.Log;

import com.github.catvod.crawler.Spider;
import com.tvsource.pan.CookieStore;
import com.tvsource.pan.HostActivities;
import com.tvsource.pan.Http;
import com.tvsource.pan.Ids;
import com.tvsource.pan.QuarkClient;
import com.tvsource.pan.QuarkException;
import com.tvsource.pan.WoggClient;

import org.json.JSONObject;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class TvSourcePan extends Spider {
    private static final String TAG = "TvSourcePan";

    private Context context;
    private String searchEndpoint = "";
    private String resolveEndpoint = "";
    private QuarkClient quark;
    private WoggClient wogg;
    private boolean localWogg;

    @Override
    public void init(Context context, String extend) throws Exception {
        this.context = context.getApplicationContext();
        HostActivities.install(context);
        this.quark = new QuarkClient(new CookieStore(this.context));
        this.wogg = new WoggClient(WoggClient.DEFAULT_BASE);
        configureEndpoints(extend == null ? "" : extend.trim());
    }

    @Override
    public String searchContent(String key, boolean quick) throws Exception {
        return searchContent(key, quick, "1");
    }

    @Override
    public String searchContent(String key, boolean quick, String pg) throws Exception {
        try {
            if (localWogg) return searchWogg(key, pg);
            if (searchEndpoint.isEmpty()) throw new QuarkException("网盘搜索地址未配置");
            int page = 1;
            try {
                page = Math.max(1, Integer.parseInt(pg));
            } catch (Exception ignored) {
            }
            String url = withQuery(searchEndpoint, "wd=" + Http.encode(key) + "&pg=" + page);
            Http.Response response = Http.get(url, null, pythonHeaders());
            if (response.status != 200) return error("网盘搜索暂时不可用（HTTP " + response.status + "）");
            JSONObject json = new JSONObject(response.body);
            if (json.optInt("code", 1) == 0) return error(json.optString("msg", "网盘搜索失败"));
            return response.body;
        } catch (Exception error) {
            logFailure("search", error);
            return error(friendly(error, "网盘搜索失败，请稍后重试"));
        }
    }

    @Override
    public String detailContent(List<String> ids) throws Exception {
        try {
            if (ids == null || ids.isEmpty()) throw new QuarkException("缺少网盘结果 ID");
            Ids.SearchRef ref = Ids.parseSearch(ids.get(0));
            if (!"quark".equals(ref.drive)) throw new QuarkException("当前仅支持夸克网盘");
            if (localWogg && "wogg".equals(ref.source)) return woggDetail(ref, ids.get(0));
            if (resolveEndpoint.isEmpty()) throw new QuarkException("分享解析地址未配置");

            ResolvedShare resolved = resolveShare(ids.get(0));
            ref = Ids.parseSearch(resolved.id);
            String shareUrl = resolved.url;
            quark.ensureLogin();
            QuarkClient.Share share = quark.parseShare(shareUrl, ref.passcode);
            List<Ids.Episode> episodes = quark.listVideos(share);

            return detailJson(resolved.id, ref.title, ref.poster, ref.year, "", share.shareId, episodes);
        } catch (Exception error) {
            logFailure("detail", error);
            return error(friendly(error, "读取夸克分享失败"));
        }
    }

    @Override
    public String playerContent(String flag, String id, List<String> vipFlags) throws Exception {
        try {
            Ids.Episode episode = Ids.parseEpisode(id);
            quark.ensureLogin();
            QuarkClient.Playback playback = quark.getPlayback(episode);

            JSONObject header = new JSONObject();
            header.put("User-Agent", playback.userAgent);
            header.put("Referer", "https://pan.quark.cn/");
            if (!playback.cookie.isEmpty()) header.put("Cookie", playback.cookie);

            JSONObject result = new JSONObject();
            result.put("parse", 0);
            result.put("url", playback.url);
            result.put("header", header);
            return result.toString();
        } catch (Exception error) {
            logFailure("player", error);
            JSONObject result = new JSONObject();
            result.put("parse", 0);
            result.put("code", 0);
            result.put("msg", friendly(error, "获取夸克播放地址失败"));
            return result.toString();
        }
    }

    private String searchWogg(String keyword, String pageText) throws Exception {
        int page = 1;
        try {
            page = Math.max(1, Integer.parseInt(pageText));
        } catch (Exception ignored) {
        }
        WoggClient.SearchResult search = wogg.search(keyword, page);
        org.json.JSONArray list = new org.json.JSONArray();
        for (WoggClient.SearchItem item : search.items) {
            Ids.SearchRef ref = new Ids.SearchRef();
            ref.linkId = item.detailId;
            ref.drive = "quark";
            ref.title = item.title;
            ref.source = "wogg";
            ref.poster = item.poster;
            ref.year = item.year;
            ref.status = item.status;

            JSONObject vod = new JSONObject();
            vod.put("vod_id", Ids.encodeSearch(ref));
            vod.put("vod_name", item.title);
            if (!item.poster.isEmpty()) vod.put("vod_pic", item.poster);
            vod.put("vod_remarks", woggRemarks(item.year, item.status));
            vod.put("type_name", "网盘");
            list.put(vod);
        }
        JSONObject result = new JSONObject();
        result.put("code", 1);
        result.put("page", search.page);
        result.put("pagecount", search.pageCount);
        result.put("limit", 20);
        result.put("total", list.length());
        result.put("list", list);
        return result.toString();
    }

    private String woggDetail(Ids.SearchRef ref, String encodedId) throws Exception {
        WoggClient.Detail detail = wogg.detail(ref.linkId);
        if (detail.shares.isEmpty()) throw new QuarkException("玩偶哥哥详情页没有可用的夸克分享");
        quark.ensureLogin();

        List<Ids.Episode> episodes = null;
        QuarkClient.Share selectedShare = null;
        int attempted = 0;
        for (WoggClient.ShareLink link : detail.shares) {
            if (attempted >= 6) break;
            attempted++;
            try {
                QuarkClient.Share share = quark.parseShare(link.url, link.passcode);
                List<Ids.Episode> candidate = quark.listVideos(share);
                episodes = candidate;
                selectedShare = share;
                break;
            } catch (Exception error) {
                if (!canTryNextShare(error)) throw error;
            }
        }
        if (episodes == null || selectedShare == null) {
            throw new QuarkException("这个结果的夸克分享已失效，请返回选择其他搜索结果");
        }
        String title = detail.title.isEmpty() ? ref.title : detail.title;
        return detailJson(encodedId, title, ref.poster, ref.year, detail.content,
                selectedShare.shareId, episodes);
    }

    private String detailJson(
            String vodId,
            String title,
            String poster,
            String year,
            String content,
            String shareId,
            List<Ids.Episode> episodes
    ) throws Exception {
        JSONObject vod = new JSONObject();
        vod.put("vod_id", vodId);
        vod.put("vod_name", title == null || title.isEmpty() ? "夸克网盘分享" : title);
        if (poster != null && !poster.isEmpty()) vod.put("vod_pic", poster);
        if (year != null && !year.isEmpty()) vod.put("vod_year", year);
        vod.put("vod_remarks", "夸克 · " + episodes.size() + " 个视频");
        String description = content == null ? "" : content.trim();
        String playbackNote = "选集由 TV 直接读取夸克分享；播放前会转存到本账号 TVSource/"
                + shareId + " 专用目录，视频流不经过自建服务器。";
        vod.put("vod_content", description.isEmpty() ? playbackNote : description + "\n\n" + playbackNote);
        vod.put("vod_play_from", "夸克原画");

        StringBuilder playUrl = new StringBuilder();
        for (int index = 0; index < episodes.size(); index++) {
            Ids.Episode episode = episodes.get(index);
            if (index > 0) playUrl.append('#');
            playUrl.append(displayName(episode)).append('$').append(Ids.encodeEpisode(episode));
        }
        vod.put("vod_play_url", playUrl.toString());

        JSONObject result = new JSONObject();
        result.put("code", 1);
        result.put("list", new org.json.JSONArray().put(vod));
        return result.toString();
    }

    private static boolean canTryNextShare(Exception error) {
        if (!(error instanceof QuarkException)) return false;
        String message = error.getMessage();
        if (message == null) return false;
        if (message.contains("登录") || message.contains("授权") || message.contains("频繁")
                || message.contains("空间")) {
            return false;
        }
        return message.contains("失效") || message.contains("不存在") || message.contains("提取码")
                || message.contains("访问码") || message.contains("没有可播放")
                || message.contains("违规") || message.contains("取消") || message.contains("过期");
    }

    private ResolvedShare resolveShare(String encodedId) throws Exception {
        String url = withQuery(resolveEndpoint, "id=" + Http.encode(encodedId) + "&auto=1");
        Http.Response response = Http.get(url, null, pythonHeaders());
        JSONObject json;
        try {
            json = new JSONObject(response.body);
        } catch (Exception error) {
            throw new QuarkException("分享解析服务返回异常");
        }
        if (response.status != 200) {
            throw new QuarkException(json.optString("error", "分享链接获取失败（HTTP " + response.status + "）"));
        }
        String shareUrl = json.optString("url", "");
        if (shareUrl.isEmpty()) throw new QuarkException("分享解析服务未返回链接");
        ResolvedShare resolved = new ResolvedShare();
        resolved.url = shareUrl;
        resolved.id = json.optString("id", encodedId);
        return resolved;
    }

    private void configureEndpoints(String extend) throws Exception {
        String base = "";
        String mode = "";
        String woggBase = "";
        if (extend.startsWith("{")) {
            JSONObject object = new JSONObject(extend);
            searchEndpoint = object.optString("search", "");
            resolveEndpoint = object.optString("resolve", "");
            base = object.optString("base", "");
            mode = object.optString("mode", "");
            woggBase = object.optString("woggBase", object.optString("wogg_base", ""));
        } else if (extend.startsWith("http://") || extend.startsWith("https://")) {
            base = extend;
        }
        localWogg = "wogg".equals(mode);
        if (!woggBase.isEmpty()) wogg = new WoggClient(woggBase);
        if (!base.isEmpty()) {
            base = base.replaceAll("/+$", "");
            if (searchEndpoint.isEmpty()) searchEndpoint = base + "/pan/sopan?drive=quark";
            if (resolveEndpoint.isEmpty()) resolveEndpoint = base + "/api/pan/resolve";
        }
    }

    private static Map<String, String> pythonHeaders() {
        Map<String, String> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        return headers;
    }

    private static String withQuery(String url, String query) {
        return url + (url.contains("?") ? "&" : "?") + query;
    }

    private static String displayName(Ids.Episode episode) {
        String name = episode.name;
        int dot = name.lastIndexOf('.');
        if (dot > 0) name = name.substring(0, dot);
        name = name.replace('#', ' ').replace('$', ' ').trim();
        if (!episode.directory.isEmpty()) {
            String[] parts = episode.directory.split(" / ");
            String folder = parts[parts.length - 1];
            if (!folder.isEmpty() && !name.contains(folder)) name = folder + " · " + name;
        }
        return name.isEmpty() ? "播放" : name;
    }

    private static String woggRemarks(String year, String status) {
        StringBuilder value = new StringBuilder("玩偶哥哥");
        if (year != null && !year.isEmpty()) value.append(" · ").append(year);
        if (status != null && !status.isEmpty()) value.append(" · ").append(status);
        return value.toString();
    }

    private static String friendly(Exception error, String fallback) {
        if (error instanceof QuarkException) return error.getMessage();
        String message = error.getMessage();
        if (message != null && message.contains("timeout")) return "连接夸克超时，请检查电视网络后重试";
        return fallback;
    }

    private static String error(String message) throws Exception {
        JSONObject result = new JSONObject();
        result.put("code", 0);
        result.put("msg", message);
        return result.toString();
    }

    private static void logFailure(String stage, Exception error) {
        String message = error.getMessage();
        if (message == null || message.trim().isEmpty()) message = "no message";
        message = message.replaceAll("(?i)https?://\\S+", "<url>");
        if (message.length() > 160) message = message.substring(0, 160);
        Log.w(TAG, stage + " failed: " + error.getClass().getSimpleName() + ": " + message);
    }

    private static final class ResolvedShare {
        String url;
        String id;
    }
}
