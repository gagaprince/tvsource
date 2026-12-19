package com.tvsource.pan;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.os.Bundle;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.ref.WeakReference;
import java.util.Collections;
import java.util.Map;
import java.util.Set;
import java.util.WeakHashMap;

public final class HostActivities implements Application.ActivityLifecycleCallbacks {
    private static final Set<Application> REGISTERED =
            Collections.newSetFromMap(new WeakHashMap<Application, Boolean>());
    private static volatile WeakReference<Activity> foreground =
            new WeakReference<Activity>(null);

    private HostActivities() {
    }

    public static void install(Context context) {
        if (context == null) return;
        Context applicationContext = context.getApplicationContext();
        if (!(applicationContext instanceof Application)) return;
        Application application = (Application) applicationContext;
        synchronized (REGISTERED) {
            if (!REGISTERED.add(application)) return;
        }
        application.registerActivityLifecycleCallbacks(new HostActivities());
    }

    static Activity current() {
        Activity activity = foreground.get();
        if (usable(activity)) return activity;

        activity = fromFongmiApp();
        if (usable(activity)) return remember(activity);
        activity = fromMarcoMovie();
        if (usable(activity)) return remember(activity);
        activity = fromActivityThread();
        if (usable(activity)) return remember(activity);
        return null;
    }

    static void allowInteractiveUi() {
        try {
            Class<?> stylerClass =
                    Class.forName("com.pilipala.marcomovie.PluginDialogStyler");
            try {
                Method method = stylerClass.getDeclaredMethod(
                        "allowInteractivePluginUi", long.class);
                method.setAccessible(true);
                method.invoke(null, 180000L);
                return;
            } catch (NoSuchMethodException ignored) {
            }
            Method method = stylerClass.getDeclaredMethod("allowInteractivePluginUi");
            method.setAccessible(true);
            method.invoke(null);
        } catch (Throwable ignored) {
        }
    }

    private static Activity fromFongmiApp() {
        try {
            Class<?> appClass = Class.forName("com.fongmi.android.tv.App");
            Method method = appClass.getMethod("activity");
            Object value = method.invoke(null);
            return value instanceof Activity ? (Activity) value : null;
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static Activity fromMarcoMovie() {
        try {
            Class<?> activityClass =
                    Class.forName("com.pilipala.marcomovie.MainActivity");
            Field field = activityClass.getDeclaredField("activeActivity");
            if (!Modifier.isStatic(field.getModifiers())) return null;
            field.setAccessible(true);
            Object value = field.get(null);
            return value instanceof Activity ? (Activity) value : null;
        } catch (Throwable ignored) {
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static Activity fromActivityThread() {
        try {
            Class<?> threadClass = Class.forName("android.app.ActivityThread");
            Method current = threadClass.getMethod("currentActivityThread");
            Object thread = current.invoke(null);
            if (thread == null) return null;
            Field activitiesField = threadClass.getDeclaredField("mActivities");
            activitiesField.setAccessible(true);
            Object activities = activitiesField.get(thread);
            if (!(activities instanceof Map)) return null;
            for (Object record : ((Map<Object, Object>) activities).values()) {
                if (record == null) continue;
                Field activityField = record.getClass().getDeclaredField("activity");
                activityField.setAccessible(true);
                Object value = activityField.get(record);
                if (value instanceof Activity && usable((Activity) value)) {
                    return (Activity) value;
                }
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static Activity remember(Activity activity) {
        foreground = new WeakReference<Activity>(activity);
        return activity;
    }

    private static boolean usable(Activity activity) {
        return activity != null && !activity.isFinishing() && !activity.isDestroyed();
    }

    @Override
    public void onActivityCreated(Activity activity, Bundle savedInstanceState) {
    }

    @Override
    public void onActivityStarted(Activity activity) {
        if (usable(activity)) remember(activity);
    }

    @Override
    public void onActivityResumed(Activity activity) {
        if (usable(activity)) remember(activity);
    }

    @Override
    public void onActivityPaused(Activity activity) {
    }

    @Override
    public void onActivityStopped(Activity activity) {
    }

    @Override
    public void onActivitySaveInstanceState(Activity activity, Bundle outState) {
    }

    @Override
    public void onActivityDestroyed(Activity activity) {
        Activity current = foreground.get();
        if (current == activity) foreground = new WeakReference<Activity>(null);
    }
}
