package com.tvsource.pan;

import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

public final class Ids {
    private Ids() {
    }

    public static SearchRef parseSearch(String value) throws Exception {
        JSONArray array = new JSONArray(new String(decode(value), "UTF-8"));
        if (array.length() < 4) throw new IllegalArgumentException("搜索结果 ID 不完整");
        SearchRef ref = new SearchRef();
        ref.linkId = array.optInt(0);
        ref.drive = array.optString(1);
        ref.passcode = array.optString(2);
        ref.title = array.optString(3);
        ref.source = array.optString(4, "sopan");
        ref.poster = array.optString(5, "");
        ref.year = array.optString(6, "");
        ref.status = array.optString(7, "");
        return ref;
    }

    public static String encodeSearch(SearchRef ref) throws Exception {
        JSONArray array = new JSONArray();
        array.put(ref.linkId);
        array.put(ref.drive);
        array.put(ref.passcode == null ? "" : ref.passcode);
        array.put(ref.title == null ? "" : ref.title);
        array.put(ref.source == null ? "sopan" : ref.source);
        array.put(ref.poster == null ? "" : ref.poster);
        array.put(ref.year == null ? "" : ref.year);
        array.put(ref.status == null ? "" : ref.status);
        return encode(array.toString().getBytes("UTF-8"));
    }

    public static String encodeEpisode(Episode episode) throws Exception {
        JSONObject object = new JSONObject();
        object.put("v", 1);
        object.put("pwd", episode.shareId);
        object.put("pass", episode.passcode);
        object.put("parent", episode.parentFid);
        object.put("fid", episode.fid);
        object.put("token", episode.shareToken);
        object.put("name", episode.name);
        object.put("size", episode.size);
        return encode(object.toString().getBytes("UTF-8"));
    }

    public static Episode parseEpisode(String value) throws Exception {
        JSONObject object = new JSONObject(new String(decode(value), "UTF-8"));
        Episode episode = new Episode();
        episode.shareId = object.getString("pwd");
        episode.passcode = object.optString("pass");
        episode.parentFid = object.optString("parent", "0");
        episode.fid = object.getString("fid");
        episode.shareToken = object.getString("token");
        episode.name = object.optString("name", "");
        episode.size = object.optLong("size");
        return episode;
    }

    private static byte[] decode(String value) {
        return Base64.decode(value, Base64.URL_SAFE | Base64.NO_WRAP);
    }

    private static String encode(byte[] value) {
        return Base64.encodeToString(value, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
    }

    public static final class SearchRef {
        public int linkId;
        public String drive;
        public String passcode;
        public String title;
        public String source = "sopan";
        public String poster = "";
        public String year = "";
        public String status = "";
    }

    public static final class Episode {
        public String shareId;
        public String passcode;
        public String parentFid;
        public String fid;
        public String shareToken;
        public String name;
        public long size;
        public String directory = "";
    }
}
