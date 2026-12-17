#!/usr/bin/env python3
"""Exercise the OHOS password field choice and renderer refresh without a device."""
from pathlib import Path
import subprocess
import tempfile

SRC = Path(__file__).resolve().parents[1] / "src" / "components"
browser = (SRC / "password_manager/core/browser/password_form_filling.cc").read_text()
renderer = (SRC / "autofill/content/renderer/password_autofill_agent.cc").read_text()
agent = (SRC / "autofill/content/renderer/autofill_agent.cc").read_text()
start = agent.index("bool IsPendingLoginUsername(")
pending = agent[start:agent.index("\n}", start) + 2]
# Reject the competing query before it consumes the field's throttle window.
show = agent.index("void AutofillAgent::ShowSuggestions(")
throttle = agent.index("if (ShouldThrottleAskForValuesToFill(", show)
assert "IsPendingLoginUsername(form, field)" in agent[show:throttle]
start = browser.index("autofill::FieldRendererId VisibleLoginPasswordForSelection(")
choose = browser[start:browser.index("\n}", start) + 2]
# Exercise the same binding change that precedes StoreDataForFillOnAccountSelect.
end = renderer.index("  StoreDataForFillOnAccountSelect(form_data, username_element,")
start = renderer.rindex("#if BUILDFLAG(IS_OHOS)", 0, end)
refresh = renderer[start:end]

harness = r"""
#include <cassert>
#include <map>
#include <string>
#include <vector>
#define IS_OHOS 1
#define BUILDFLAG(flag) flag
namespace autofill { using FieldRendererId = int; }

enum class FormControlType { kInputText, kInputEmail, kInputTelephone, kInputPassword };
struct Field {
  int id;
  bool password, visible;
  bool enabled = true, focusable = true, readonly = false, empty = false;
  std::string text;
  std::string hint;
  FormControlType type = FormControlType::kInputText;
  const auto& value() const { return text; }
  const auto& autocomplete_attribute() const { return hint; }
  FormControlType form_control_type() const {
    return password ? FormControlType::kInputPassword : type;
  }
  bool IsTextInputElement() const { return true; }
  int renderer_id() const { return id; }
  bool IsPasswordInputElement() const { return password; }
  bool is_visible() const { return visible; }
  bool is_enabled() const { return enabled; }
  bool is_focusable() const { return focusable; }
  bool is_readonly() const { return readonly; }
  const Field& bounds() const { return *this; }
  bool IsEmpty() const { return empty; }
};
struct PasswordForm {
  bool only_for_fallback = false;
  int username_element_renderer_id = 1, password_element_renderer_id = 2;
  int new_password_element_renderer_id = 3, confirmation_password_element_renderer_id = 0;
  struct {
    std::string scheme = "https";
    bool SchemeIs(const char* s) const { return scheme == s; }
  } url;
  struct {
    std::vector<Field> controls{{1,false,true}, {2,true,false}, {3,true,true}};
    const auto& fields() const { return controls; }
  } form_data;
};
using FormFieldData = Field;
using FormData = decltype(PasswordForm::form_data);
""" + choose + pending + r"""

struct Element {
  int id;
  bool focused;
  bool Focused() const { return focused; }
  explicit operator bool() const { return id != 0; }
};
int GetFieldRendererId(Element e) { return e.id; }
struct Info { int password_field_id; };
struct Binding { int form_renderer_id; bool wait_for_username; };
struct Renderer {
  std::map<int,Info> web_input_to_password_info_;
  std::map<int,int> times_received_fill_data_;
  bool FirstBinding(Binding form_data, Element username_element, Element password_element) {
""" + refresh + r"""
    web_input_to_password_info_[username_element.id] = {password_element.id};
    return times_received_fill_data_[form_data.form_renderer_id] == 1;
  }
};

int main() {
  // A cold click can precede the password manager's first binding.
  FormData form;
  form.controls[2].hint = "new-password";
  auto pending = [](const FormData& data) {
    return IsPendingLoginUsername(data, data.controls.front());
  };
  assert(pending(form));
  assert(!IsPendingLoginUsername(form, form.controls[2]));
  form.controls[0].type = FormControlType::kInputEmail;
  assert(pending(form));
  form.controls[0].type = FormControlType::kInputTelephone;
  assert(pending(form));
  auto allow = [&](auto change) {
    auto other = form;
    change(other.controls);
    assert(!pending(other));
  };
  allow([](auto& fields) { fields.resize(1); });
  allow([](auto& fields) { fields[0].text = "typed"; });
  allow([](auto& fields) { fields[1].visible = true; });
  allow([](auto& fields) { fields.erase(fields.begin() + 1); });
  allow([](auto& fields) { fields[2].hint = "current-password"; });
  allow([](auto& fields) { fields[2].readonly = true; });
  allow([](auto& fields) { fields[2].enabled = false; });
  allow([](auto& fields) { fields.push_back({4, true, true}); });
  allow([](auto& fields) { fields.push_back({4, false, true}); });

  const PasswordForm login;
  assert(VisibleLoginPasswordForSelection(login) == 3);
  auto reject = [](auto change) {
    PasswordForm form;
    change(form);
    assert(!VisibleLoginPasswordForSelection(form));
  };
  reject([](auto& f) { f.form_data.controls[1].visible = true; });
  reject([](auto& f) { f.form_data.controls[2].visible = false; });
  reject([](auto& f) { f.form_data.controls[2].readonly = true; });
  reject([](auto& f) { f.form_data.controls[2].enabled = false; });
  reject([](auto& f) { f.form_data.controls[2].focusable = false; });
  reject([](auto& f) { f.form_data.controls[2].empty = true; });
  reject([](auto& f) { f.form_data.controls[0].visible = false; });
  reject([](auto& f) { f.confirmation_password_element_renderer_id = 4; });
  reject([](auto& f) { f.form_data.controls.push_back({4,true,false}); });
  reject([](auto& f) { f.only_for_fallback = true; });
  reject([](auto& f) { f.url.scheme = "http"; });
  reject([](auto& f) { f.password_element_renderer_id = 0; });
  reject([](auto& f) { f.new_password_element_renderer_id = 0; });

  // SMS and password tabs can share an unowned form (renderer id zero).
  Renderer r;
  assert(r.FirstBinding({0,true}, {1,false}, {2,false}));
  assert(r.FirstBinding({0,true}, {1,true}, {3,false}));
  assert(!r.FirstBinding({0,true}, {1,true}, {3,false}));
  assert(r.FirstBinding({0,true}, {4,false}, {5,true}));
  assert(!r.FirstBinding({0,true}, {6,false}, {7,false}));
  assert(!r.FirstBinding({0,false}, {8,true}, {9,false}));
}
"""

with tempfile.TemporaryDirectory() as tmp:
    binary = Path(tmp) / "login_fields"
    subprocess.run(["g++", "-std=c++20", "-x", "c++", "-", "-o", binary],
                   text=True, input=harness, check=True)
    subprocess.run([binary], check=True)
print("Password field selection and focused login form refresh passed")
