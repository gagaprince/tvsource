package com.github.catvod.spider;

import android.content.Context;

public final class Init {
    private static volatile Context context;

    private Init() {
    }

    public static void init(Context context) {
        Init.context = context == null ? null : context.getApplicationContext();
    }

    public static Context context() {
        return context;
    }
}
