package com.tvsource.pan;

public class QuarkException extends Exception {
    public QuarkException(String message) {
        super(message);
    }

    public QuarkException(String message, Throwable cause) {
        super(message, cause);
    }
}
