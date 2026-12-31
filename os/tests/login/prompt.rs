// Included only by the installed console program of the isolated login test.
// The installer, LUKS2 prompt and password hashing use the ordinary paths.
unsafe extern "C" {
    fn nx_console_login(user: *const c_char, password: *const u8, length: usize) -> c_int;
}

pub(super) fn login_fixture(user: &str, encoded: &str, menu: bool) -> Result<Login, String> {
    Interactive::get()?.encoded(encoded)?;
    let Some(password) = Password::read(
        if menu {
            "Password: "
        } else {
            "Current password: "
        },
        menu,
    )?
    else {
        return Ok(Login::Menu);
    };
    password.validate()?;
    let user = CString::new(user).map_err(|_| "invalid local account")?;
    // SAFETY: user is NUL-terminated. Both buffers outlive this synchronous
    // transaction and the C adapter does not retain either pointer.
    let result =
        unsafe { nx_console_login(user.as_ptr(), password.bytes.as_ptr(), password.length) };
    drop(password);
    match result {
        1 => {
            println!("NX-PAM-LOGIN auth and account accepted");
            Ok(Login::Authenticated)
        }
        -1 => {
            #[cfg(nx_login_deny)]
            println!("NX-PAM-LOGIN account refused");
            Err("Login refused".into())
        }
        _ => Err("Login refused".into()),
    }
}
