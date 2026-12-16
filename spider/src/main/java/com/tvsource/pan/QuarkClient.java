package com.tvsource.pan;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

public final class QuarkClient {
    private static final String API = "https://drive-pc.quark.cn/1/clouddrive/";
    private static final String UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) " +
            "quark-cloud-drive/2.5.20 Chrome/100.0.4896.160 Electron/18.3.5.4-b478491100 " +
            "Safari/537.36 Channel/pckk_other_ch";
    private static final long MIN_VIDEO_SIZE = 5L * 1024 * 1024;
    private static final int PAGE_SIZE = 200;
    private static final int MAX_DIRECTORIES = 40;
    private static final int MAX_DEPTH = 4;
    private static final int MAX_VIDEOS = 500;

    private final Http.Cookies cookies;
    private final LinkedHashMap<String, String> shareTokens = new LinkedHashMap<String, String>() {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, String> eldest) {
            return size() > 12;
        }
    };
    private final Map<String, String> shareFolders = new HashMap<>();
    private final Map<String, String> savedFiles = new HashMap<>();

    public QuarkClient(CookieStore store) {
        cookies = new Http.Cookies(store);
    }

    public void ensureLogin() throws Exception {
        if (cookies.hasLoginCookie()) return;
        QrAuth.login(cookies);
        if (!cookies.hasLoginCookie()) throw new QuarkException("夸克授权未完成，请重试");
    }

    public Share parseShare(String url, String fallbackPasscode) throws QuarkException {
        try {
            java.net.URL parsed = new java.net.URL(url);
            String host = parsed.getHost() == null ? "" : parsed.getHost().toLowerCase(Locale.ROOT);
            if (!host.equals("pan.quark.cn") && !host.endsWith(".pan.quark.cn")) {
                throw new QuarkException("只支持夸克网盘分享链接");
            }
            String path = parsed.getPath();
            int index = path.indexOf("/s/");
            if (index < 0) throw new QuarkException("无法识别夸克分享链接");
            String remainder = path.substring(index + 3);
            String shareId = remainder.split("/", 2)[0];
            if (!shareId.matches("[A-Za-z0-9_-]+")) throw new QuarkException("夸克分享 ID 无效");
            String passcode = fallbackPasscode == null ? "" : fallbackPasscode;
            Map<String, String> query = parseQuery(parsed.getQuery());
            if (query.containsKey("pwd")) passcode = query.get("pwd");
            if (query.containsKey("passcode")) passcode = query.get("passcode");
            return new Share(shareId, passcode);
        } catch (QuarkException error) {
            throw error;
        } catch (Exception error) {
            throw new QuarkException("夸克分享链接无效");
        }
    }

    public List<Ids.Episode> listVideos(Share share) throws Exception {
        String token = shareToken(share);
        ArrayDeque<Directory> queue = new ArrayDeque<>();
        Set<String> visited = new HashSet<>();
        List<Ids.Episode> videos = new ArrayList<>();
        queue.add(new Directory("0", "", 0));
        int directoriesVisited = 0;

        while (!queue.isEmpty() && videos.size() < MAX_VIDEOS && directoriesVisited < MAX_DIRECTORIES) {
            Directory directory = queue.removeFirst();
            if (!visited.add(directory.fid)) continue;
            directoriesVisited++;
            Page page = listPage(share, token, directory.fid, 1);
            while (true) {
                for (JSONObject item : page.items) {
                    String fid = item.optString("fid");
                    if (fid.isEmpty()) continue;
                    boolean isDirectory = item.optBoolean("dir", false) || "0".equals(item.optString("file_type")) && item.optBoolean("dir", false);
                    String name = item.optString("file_name", "");
                    if (isDirectory) {
                        if (directory.depth < MAX_DEPTH) {
                            String childPath = directory.path.isEmpty() ? name : directory.path + " / " + name;
                            queue.addLast(new Directory(fid, childPath, directory.depth + 1));
                        }
                        continue;
                    }
                    if (!isVideo(item, name)) continue;
                    long size = item.optLong("size", 0);
                    if (size > 0 && size < MIN_VIDEO_SIZE) continue;
                    Ids.Episode episode = new Ids.Episode();
                    episode.shareId = share.shareId;
                    episode.passcode = share.passcode;
                    episode.parentFid = directory.fid;
                    episode.fid = fid;
                    episode.shareToken = item.optString("share_fid_token");
                    episode.name = name;
                    episode.size = size;
                    episode.directory = directory.path;
                    if (!episode.shareToken.isEmpty()) videos.add(episode);
                    if (videos.size() >= MAX_VIDEOS) break;
                }
                if (videos.size() >= MAX_VIDEOS || !page.hasMore) break;
                page = listPage(share, token, directory.fid, page.number + 1);
            }
        }

        if (videos.isEmpty()) throw new QuarkException("这个分享里没有可播放的视频，或需要换一个结果");
        Collections.sort(videos, new EpisodeComparator());
        return videos;
    }

    public Playback getPlayback(Ids.Episode episode) throws Exception {
        Share share = new Share(episode.shareId, episode.passcode);
        String stoken = shareToken(share);
        String savedFid = savedFiles.get(episode.fid);
        if (savedFid == null) {
            String directoryId = ensureShareDirectory(share.shareId);
            savedFid = findExistingFile(directoryId, episode.name, episode.size);
            if (savedFid == null) savedFid = saveFile(share, stoken, episode, directoryId);
            savedFiles.put(episode.fid, savedFid);
        }

        JSONObject request = new JSONObject();
        request.put("fids", new JSONArray().put(savedFid));
        JSONObject response = api("POST", "file/download?sys=win32&ve=2.5.56", request);
        JSONArray data = response.optJSONArray("data");
        if (data == null || data.length() == 0) throw new QuarkException("夸克未返回播放地址，请稍后重试");
        JSONObject first = data.optJSONObject(0);
        String url = first == null ? "" : first.optString("download_url", first.optString("url", ""));
        if (url.isEmpty()) throw new QuarkException("夸克播放地址为空，可能是文件格式或账号权限受限");

        Playback playback = new Playback();
        playback.url = url;
        playback.cookie = cookies.header();
        playback.userAgent = UA;
        return playback;
    }

    private String shareToken(Share share) throws Exception {
        String cacheKey = share.shareId + "\n" + share.passcode;
        String cached = shareTokens.get(cacheKey);
        if (cached != null) return cached;
        JSONObject request = new JSONObject();
        request.put("pwd_id", share.shareId);
        request.put("passcode", share.passcode);
        request.put("support_visit_limit_private_share", true);
        JSONObject response = api("POST", "share/sharepage/token", request);
        JSONObject data = response.optJSONObject("data");
        String token = data == null ? "" : data.optString("stoken");
        if (token.isEmpty()) throw new QuarkException("无法打开夸克分享，可能已失效或需要提取码");
        shareTokens.put(cacheKey, token);
        return token;
    }

    private Page listPage(Share share, String token, String directoryId, int number) throws Exception {
        String query = "share/sharepage/detail"
                + "?pwd_id=" + Http.encode(share.shareId)
                + "&stoken=" + Http.encode(token)
                + "&pdir_fid=" + Http.encode(directoryId)
                + "&force=0&_page=" + number + "&_size=" + PAGE_SIZE
                + "&_fetch_total=1&_sort=file_type:asc,file_name:asc";
        JSONObject response = api("GET", query, null);
        JSONObject data = response.optJSONObject("data");
        JSONArray array = data == null ? null : data.optJSONArray("list");
        List<JSONObject> items = new ArrayList<>();
        if (array != null) {
            for (int index = 0; index < array.length(); index++) items.add(array.optJSONObject(index));
        }
        JSONObject metadata = response.optJSONObject("metadata");
        int total = metadata == null ? -1 : metadata.optInt("_total", -1);
        boolean hasMore = items.size() >= PAGE_SIZE && (total < 0 || number * PAGE_SIZE < total);
        return new Page(number, items, hasMore);
    }

    private String ensureShareDirectory(String shareId) throws Exception {
        String cached = shareFolders.get(shareId);
        if (cached != null) return cached;
        String root = findOrCreateFolder("0", "TVSource");
        String folder = findOrCreateFolder(root, shareId);
        shareFolders.put(shareId, folder);
        return folder;
    }

    private String findOrCreateFolder(String parentId, String name) throws Exception {
        String existing = findFolder(parentId, name);
        if (existing != null) return existing;
        JSONObject request = new JSONObject();
        request.put("pdir_fid", parentId);
        request.put("file_name", name);
        request.put("dir_init_lock", false);
        request.put("dir_path", "");
        JSONObject response = api("POST", "file", request);
        JSONObject data = response.optJSONObject("data");
        String fid = data == null ? "" : data.optString("fid");
        if (fid.isEmpty()) throw new QuarkException("无法创建夸克转存目录，请检查账号空间");
        return fid;
    }

    private String findFolder(String parentId, String name) throws Exception {
        for (JSONObject item : listFiles(parentId)) {
            boolean directory = item.optBoolean("dir", false) || "0".equals(item.optString("file_type"));
            if (directory && name.equals(item.optString("file_name"))) return item.optString("fid");
        }
        return null;
    }

    private String findExistingFile(String parentId, String name, long size) throws Exception {
        for (JSONObject item : listFiles(parentId)) {
            if (!name.equals(item.optString("file_name"))) continue;
            long existingSize = item.optLong("size", -1);
            if (size <= 0 || existingSize < 0 || size == existingSize) return item.optString("fid");
        }
        return null;
    }

    private List<JSONObject> listFiles(String parentId) throws Exception {
        List<JSONObject> result = new ArrayList<>();
        int page = 1;
        while (page <= 10) {
            String path = "file/sort?pdir_fid=" + Http.encode(parentId)
                    + "&_page=" + page + "&_size=" + PAGE_SIZE
                    + "&_sort=file_type:asc,updated_at:desc";
            JSONObject response = api("GET", path, null);
            JSONObject data = response.optJSONObject("data");
            JSONArray array = data == null ? null : data.optJSONArray("list");
            if (array == null) break;
            for (int index = 0; index < array.length(); index++) result.add(array.optJSONObject(index));
            if (array.length() < PAGE_SIZE) break;
            page++;
        }
        return result;
    }

    private String saveFile(Share share, String token, Ids.Episode episode, String targetId) throws Exception {
        JSONObject request = new JSONObject();
        request.put("fid_list", new JSONArray().put(episode.fid));
        request.put("fid_token_list", new JSONArray().put(episode.shareToken));
        request.put("to_pdir_fid", targetId);
        request.put("pwd_id", share.shareId);
        request.put("stoken", token);
        request.put("pdir_fid", episode.parentFid);
        request.put("pdir_save_all", false);
        request.put("exclude_fids", new JSONArray());
        request.put("scene", "link");
        JSONObject response = api("POST", "share/sharepage/save", request);
        JSONObject data = response.optJSONObject("data");
        String taskId = data == null ? "" : data.optString("task_id");
        if (taskId.isEmpty()) {
            String fid = data == null ? "" : data.optString("fid");
            if (!fid.isEmpty()) return fid;
            throw new QuarkException("夸克转存任务创建失败，请稍后重试");
        }

        for (int retry = 0; retry < 90; retry++) {
            if (retry > 0) Thread.sleep(1000);
            JSONObject task = api("GET", "task?task_id=" + Http.encode(taskId) + "&retry_index=" + retry, null);
            JSONObject taskData = task.optJSONObject("data");
            if (taskData == null) continue;
            String fid = extractSavedFid(taskData);
            if (!fid.isEmpty()) return fid;
            int status = taskData.optInt("status", 0);
            if (status == 3) {
                String message = taskData.optString("message", "");
                throw new QuarkException("夸克转存失败" + (message.isEmpty() ? "" : "：" + message));
            }
        }
        throw new QuarkException("夸克转存超时，请稍后重新点击播放");
    }

    private String extractSavedFid(JSONObject data) {
        JSONObject saveAs = data.optJSONObject("save_as");
        JSONArray fids = saveAs == null ? null : saveAs.optJSONArray("save_as_top_fids");
        if (fids != null && fids.length() > 0) return fids.optString(0);
        return data.optString("fid");
    }

    private JSONObject api(String method, String pathAndQuery, JSONObject body) throws Exception {
        String separator = pathAndQuery.contains("?") ? "&" : "?";
        String url = API + pathAndQuery + separator + "pr=ucpro&fr=pc&uc_param_str=";
        Map<String, String> headers = new HashMap<>();
        headers.put("User-Agent", UA);
        headers.put("Referer", "https://pan.quark.cn/");
        headers.put("Origin", "https://pan.quark.cn");
        if (body != null) headers.put("Content-Type", "application/json");
        Http.Response response = "GET".equals(method)
                ? Http.get(url, cookies, headers)
                : Http.post(url, body == null ? "{}" : body.toString(), cookies, headers);
        if (response.status == 401 || response.status == 403) {
            throw new QuarkException("夸克登录已失效，请重新打开网盘结果扫码");
        }
        JSONObject json;
        try {
            json = new JSONObject(response.body);
        } catch (Exception error) {
            throw new QuarkException("夸克接口返回异常（HTTP " + response.status + "）");
        }
        int status = json.optInt("status", response.status);
        if (response.status != 200 || status != 200) {
            String message = json.optString("message", "");
            if (message.isEmpty()) message = "HTTP " + response.status;
            if (message.length() > 120) message = message.substring(0, 120);
            throw new QuarkException(friendlyApiError(status, message));
        }
        return json;
    }

    private String friendlyApiError(int status, String message) {
        if (message.contains("登录") || message.contains("登陆") || message.toLowerCase(Locale.ROOT).contains("login")) {
            cookies.clear();
            return "夸克登录已失效，请重新打开网盘结果扫码";
        }
        if (status == 429 || message.contains("频繁")) return "夸克操作过于频繁，请稍后再试";
        if (message.contains("空间")) return "夸克账号空间不足，请先清理专用转存目录";
        return "夸克：" + message;
    }

    private static boolean isVideo(JSONObject item, String name) {
        if ("video".equals(item.optString("obj_category"))) return true;
        String lower = name.toLowerCase(Locale.ROOT);
        String[] extensions = {
                ".mp4", ".mkv", ".avi", ".mov", ".ts", ".m2ts", ".flv", ".wmv",
                ".rmvb", ".webm", ".mpg", ".mpeg", ".m4v", ".3gp"
        };
        for (String extension : extensions) if (lower.endsWith(extension)) return true;
        return false;
    }

    private static Map<String, String> parseQuery(String query) throws Exception {
        Map<String, String> values = new HashMap<>();
        if (query == null || query.isEmpty()) return values;
        for (String part : query.split("&")) {
            int index = part.indexOf('=');
            String key = index < 0 ? part : part.substring(0, index);
            String value = index < 0 ? "" : part.substring(index + 1);
            values.put(java.net.URLDecoder.decode(key, "UTF-8"), java.net.URLDecoder.decode(value, "UTF-8"));
        }
        return values;
    }

    public static final class Share {
        public final String shareId;
        public final String passcode;

        Share(String shareId, String passcode) {
            this.shareId = shareId;
            this.passcode = passcode == null ? "" : passcode;
        }
    }

    public static final class Playback {
        public String url;
        public String cookie;
        public String userAgent;
    }

    private static final class Directory {
        final String fid;
        final String path;
        final int depth;

        Directory(String fid, String path, int depth) {
            this.fid = fid;
            this.path = path;
            this.depth = depth;
        }
    }

    private static final class Page {
        final int number;
        final List<JSONObject> items;
        final boolean hasMore;

        Page(int number, List<JSONObject> items, boolean hasMore) {
            this.number = number;
            this.items = items;
            this.hasMore = hasMore;
        }
    }

    private static final class EpisodeComparator implements Comparator<Ids.Episode> {
        @Override
        public int compare(Ids.Episode left, Ids.Episode right) {
            int directory = left.directory.compareToIgnoreCase(right.directory);
            if (directory != 0) return directory;
            return naturalCompare(left.name, right.name);
        }

        private int naturalCompare(String left, String right) {
            int leftIndex = 0;
            int rightIndex = 0;
            while (leftIndex < left.length() && rightIndex < right.length()) {
                char l = left.charAt(leftIndex);
                char r = right.charAt(rightIndex);
                if (Character.isDigit(l) && Character.isDigit(r)) {
                    int leftStart = leftIndex;
                    int rightStart = rightIndex;
                    while (leftIndex < left.length() && Character.isDigit(left.charAt(leftIndex))) leftIndex++;
                    while (rightIndex < right.length() && Character.isDigit(right.charAt(rightIndex))) rightIndex++;
                    String leftDigits = left.substring(leftStart, leftIndex).replaceFirst("^0+(?!$)", "");
                    String rightDigits = right.substring(rightStart, rightIndex).replaceFirst("^0+(?!$)", "");
                    if (leftDigits.length() != rightDigits.length()) return leftDigits.length() - rightDigits.length();
                    int number = leftDigits.compareTo(rightDigits);
                    if (number != 0) return number;
                } else {
                    char lowerLeft = Character.toLowerCase(l);
                    char lowerRight = Character.toLowerCase(r);
                    if (lowerLeft != lowerRight) return lowerLeft - lowerRight;
                    leftIndex++;
                    rightIndex++;
                }
            }
            return left.length() - right.length();
        }
    }
}
