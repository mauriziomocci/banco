// A Debug Adapter for Java in one file, on top of the JDK's own debug interface (JDI).
// Usage: java --add-modules jdk.jdi JavaDebugAdapter.java <client port> <jvm port> <project>
// Every JVM started with "-agentlib:jdwp=...,server=n" connects to the second port.

import com.sun.jdi.*;
import com.sun.jdi.connect.*;
import com.sun.jdi.event.*;
import com.sun.jdi.request.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.stream.*;

public class JavaDebugAdapter {
  static final Path[] root = new Path[1];
  static OutputStream out;
  static int sequence = 0;
  // Breakpoints by source file, relative to the project.
  static final Map<String, List<Integer>> wanted = new ConcurrentHashMap<>();
  static final List<Machine> machines = new CopyOnWriteArrayList<>();
  // Threads, frames and objects get a number that the client sends back.
  static final Map<Integer, Object> handles = new ConcurrentHashMap<>();
  static int lastHandle = 1000;
  static final Map<String, String> sources = new ConcurrentHashMap<>();
  static volatile Machine current;
  static volatile ThreadReference stopped;

  record Machine(VirtualMachine vm) {}
  record Frame(ThreadReference thread, int depth) {}
  record Scope(ThreadReference thread, int depth) {}

  public static void main(String[] args) throws Exception {
    root[0] = Path.of(args[2]).toRealPath();
    ListeningConnector connector = Bootstrap.virtualMachineManager().listeningConnectors().stream()
        .filter(item -> item.transport().name().equals("dt_socket")).findFirst().orElseThrow();
    Map<String, Connector.Argument> options = connector.defaultArguments();
    options.get("port").setValue(args[1]);
    options.get("localAddress").setValue("127.0.0.1");
    connector.startListening(options);
    Thread accepting = new Thread(() -> {
      while (true) {
        try { follow(connector.accept(options)); }
        catch (TransportTimeoutException again) { /* keep waiting */ }
        catch (Exception error) { say("Una JVM non si è collegata: " + error.getMessage() + "\n"); }
      }
    });
    accepting.setDaemon(true);
    try (ServerSocket server = new ServerSocket(Integer.parseInt(args[0]), 1, InetAddress.getByName("127.0.0.1"));
         Socket client = server.accept()) {
      out = client.getOutputStream();
      DataInputStream in = new DataInputStream(new BufferedInputStream(client.getInputStream()));
      while (true) {
        int length = 0;
        for (String line = header(in); !line.isEmpty(); line = header(in))
          if (line.startsWith("Content-Length: ")) length = Integer.parseInt(line.substring(16).trim());
        byte[] body = in.readNBytes(length);
        Map<String, Object> request = object(new Json(new String(body, StandardCharsets.UTF_8)).read());
        if (request.get("command").equals("configurationDone")) accepting.start();
        answer(request);
      }
    } catch (EOFException gone) { /* the client left */ }
    for (Machine machine : machines) quietly(() -> machine.vm().exit(1));
    System.exit(0);
  }

  static String header(DataInputStream in) throws IOException {
    StringBuilder line = new StringBuilder();
    for (int c = in.read(); c != '\n'; c = in.read()) { if (c < 0) throw new EOFException(); if (c != '\r') line.append((char) c); }
    return line.toString();
  }

  interface Risky { void run() throws Exception; }
  static void quietly(Risky action) { try { action.run(); } catch (Exception ignored) { /* the JVM is gone */ } }

  // --- protocol ----------------------------------------------------------------------
  static synchronized void send(Map<String, Object> message) {
    try {
      message.put("seq", ++sequence);
      byte[] body = Json.write(message).getBytes(StandardCharsets.UTF_8);
      out.write(("Content-Length: " + body.length + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
      out.write(body);
      out.flush();
    } catch (IOException gone) { System.exit(0); }
  }
  static void event(String name, Map<String, Object> body) { send(map("type", "event", "event", name, "body", body)); }
  static void say(String text) { event("output", map("category", "console", "output", text)); }

  static Map<String, Object> map(Object... items) {
    Map<String, Object> result = new LinkedHashMap<>();
    for (int i = 0; i < items.length; i += 2) result.put((String) items[i], items[i + 1]);
    return result;
  }
  @SuppressWarnings("unchecked") static Map<String, Object> object(Object value) { return value == null ? Map.of() : (Map<String, Object>) value; }
  @SuppressWarnings("unchecked") static List<Object> list(Object value) { return value == null ? List.of() : (List<Object>) value; }
  static int number(Object value) { return value == null ? 0 : ((Number) value).intValue(); }

  static void answer(Map<String, Object> request) {
    String command = (String) request.get("command");
    Map<String, Object> reply = map("type", "response", "request_seq", request.get("seq"), "command", command, "success", true);
    try { reply.put("body", handle(command, object(request.get("arguments")))); }
    catch (Exception error) {
      reply.put("success", false);
      reply.put("message", error instanceof VMDisconnectedException ? "Il programma è terminato." : error.getMessage() == null ? error.toString() : error.getMessage());
    }
    send(reply);
    if (command.equals("attach")) event("initialized", map());
  }

  static Map<String, Object> handle(String command, Map<String, Object> data) throws Exception {
    switch (command) {
      case "initialize": return map("supportsConfigurationDoneRequest", true);
      case "setBreakpoints": {
        Path path = Path.of((String) object(data.get("source")).get("path"));
        List<Integer> lines = list(data.get("breakpoints")).stream().map(item -> number(object(item).get("line"))).toList();
        String name = root[0].relativize(path).toString();
        wanted.put(name, lines);
        for (Machine machine : machines) quietly(() -> place(machine, name));
        return map("breakpoints", lines.stream().map(line -> map("verified", true, "line", line)).toList());
      }
      case "threads": {
        List<Object> found = new ArrayList<>();
        // The program is the last JVM that connected: Maven came before it.
        if (!machines.isEmpty()) for (ThreadReference thread : machines.get(machines.size() - 1).vm().allThreads())
          if (thread.name().equals("main") || found.isEmpty()) found.add(0, map("id", handle(thread), "name", thread.name()));
        return map("threads", found);
      }
      case "stackTrace": {
        List<Object> frames = new ArrayList<>();
        ThreadReference thread = (ThreadReference) handles.get(number(data.get("threadId")));
        for (int depth = 0; depth < Math.min(thread.frameCount(), 40); depth++) {
          Location place = thread.frame(depth).location();
          String type = place.declaringType().name();
          frames.add(map("id", handle(new Frame(thread, depth)), "name", type.substring(type.lastIndexOf('.') + 1) + "." + place.method().name(),
              "line", Math.max(place.lineNumber(), 0), "column", 1, "source", map("path", source(place))));
        }
        return map("stackFrames", frames);
      }
      case "scopes": {
        Frame frame = (Frame) handles.get(number(data.get("frameId")));
        return map("scopes", List.of(map("name", "Locali", "variablesReference", handle(new Scope(frame.thread(), frame.depth())), "expensive", false)));
      }
      case "variables": return map("variables", variables(handles.get(number(data.get("variablesReference")))));
      case "evaluate": {
        Frame frame = (Frame) handles.get(number(data.get("frameId")));
        if (frame == null) throw new IllegalStateException("Il programma non è fermo.");
        Value value = new Evaluator(frame, (String) data.get("expression")).run();
        return map("result", show(value), "variablesReference", expandable(value) ? handle(value) : 0);
      }
      case "continue": resume(); return map("allThreadsContinued", true);
      case "next": step(StepRequest.STEP_OVER); return map();
      case "stepIn": step(StepRequest.STEP_INTO); return map();
      case "stepOut": step(StepRequest.STEP_OUT); return map();
      case "pause": {
        ThreadReference thread = (ThreadReference) handles.get(number(data.get("threadId")));
        thread.virtualMachine().suspend();
        halt(machines.stream().filter(item -> item.vm() == thread.virtualMachine()).findFirst().orElseThrow(), thread, "pause", null);
        return map();
      }
      case "disconnect": for (Machine machine : machines) quietly(() -> machine.vm().exit(1)); return map();
      default: return map();
    }
  }

  static synchronized int handle(Object value) { handles.put(++lastHandle, value); return lastHandle; }

  // --- machines ------------------------------------------------------------------------
  static void follow(VirtualMachine vm) {
    Machine machine = new Machine(vm);
    machines.add(machine);
    ExceptionRequest thrown = vm.eventRequestManager().createExceptionRequest(null, false, true);
    thrown.setSuspendPolicy(EventRequest.SUSPEND_ALL);
    thrown.enable();
    for (String name : wanted.keySet()) quietly(() -> place(machine, name));
    Thread thread = new Thread(() -> events(machine));
    thread.setDaemon(true);
    thread.start();
  }

  static String simple(String file) { String name = file.substring(file.replace('\\', '/').lastIndexOf('/') + 1); return name.substring(0, name.lastIndexOf('.')); }

  /** Put the breakpoints of a file in a JVM: in the classes it has, and in those it will load. */
  static void place(Machine machine, String file) {
    EventRequestManager requests = machine.vm().eventRequestManager();
    requests.deleteEventRequests(requests.breakpointRequests().stream().filter(item -> file.equals(item.getProperty("file"))).toList());
    requests.deleteEventRequests(requests.classPrepareRequests().stream().filter(item -> file.equals(item.getProperty("file"))).toList());
    if (wanted.getOrDefault(file, List.of()).isEmpty()) return;
    for (String pattern : List.of("*." + simple(file), "*." + simple(file) + "$*", simple(file), simple(file) + "$*")) {
      // Only one star is allowed, at an end: the wider pattern is checked again when it fires.
      String filter = pattern.startsWith("*.") && pattern.endsWith("$*") ? null : pattern;
      ClassPrepareRequest prepare = requests.createClassPrepareRequest();
      if (filter != null) prepare.addClassFilter(filter); else prepare.addSourceNameFilter(Path.of(file).getFileName().toString());
      prepare.putProperty("file", file);
      prepare.setSuspendPolicy(EventRequest.SUSPEND_ALL);
      prepare.enable();
    }
    for (ReferenceType type : machine.vm().allClasses()) quietly(() -> bind(machine, type, file));
  }

  static void bind(Machine machine, ReferenceType type, String file) {
    if (!type.isPrepared()) return;
    List<String> paths;
    try { paths = type.sourcePaths(null); } catch (AbsentInformationException none) { return; }
    String unix = file.replace('\\', '/');
    if (paths.stream().noneMatch(path -> unix.equals(path) || unix.endsWith("/" + path))) return;
    EventRequestManager requests = machine.vm().eventRequestManager();
    for (int line : wanted.getOrDefault(file, List.of())) {
      quietly(() -> {
        List<Location> places = type.locationsOfLine(line);
        if (places.isEmpty()) return;
        Location place = places.get(0);
        if (requests.breakpointRequests().stream().anyMatch(item -> item.location().equals(place))) return;
        BreakpointRequest request = requests.createBreakpointRequest(place);
        request.putProperty("file", file);
        request.setSuspendPolicy(EventRequest.SUSPEND_ALL);
        request.enable();
      });
    }
  }

  static void events(Machine machine) {
    try {
      while (true) {
        EventSet set = machine.vm().eventQueue().remove();
        boolean go = true;
        for (Event event : set) {
          if (event instanceof ClassPrepareEvent prepared) bind(machine, prepared.referenceType(), (String) prepared.request().getProperty("file"));
          else if (event instanceof BreakpointEvent hit) { halt(machine, hit.thread(), "breakpoint", null); go = false; }
          else if (event instanceof StepEvent step) { machine.vm().eventRequestManager().deleteEventRequest(step.request()); if (go) halt(machine, step.thread(), "step", null); go = false; }
          else if (event instanceof ExceptionEvent thrown) {
            // Exceptions nobody catches inside a tool like Maven are its own business.
            if (source(thrown.location()).isEmpty()) continue;
            halt(machine, thrown.thread(), "exception", thrown.exception().referenceType().name() + message(thrown.exception()));
            go = false;
          }
        }
        if (go) set.resume();
      }
    } catch (InterruptedException | VMDisconnectedException gone) {
      machines.remove(machine);
      if (current == machine) { current = null; event("continued", map()); }
    }
  }

  static String message(ObjectReference error) {
    try {
      Field field = ((ClassType) error.referenceType()).fieldByName("detailMessage");
      Value value = field == null ? null : error.getValue(field);
      return value == null ? "" : ": " + ((StringReference) value).value();
    } catch (Exception ignored) { return ""; }
  }

  static void halt(Machine machine, ThreadReference thread, String reason, String text) {
    handles.clear();
    current = machine;
    stopped = thread;
    Map<String, Object> body = map("reason", reason, "threadId", handle(thread), "allThreadsStopped", true);
    if (text != null) body.put("text", text);
    event("stopped", body);
  }

  static void resume() {
    if (current == null) throw new IllegalStateException("Il programma non è fermo.");
    handles.clear();
    current.vm().resume();
  }

  static void step(int depth) {
    EventRequestManager requests = current.vm().eventRequestManager();
    requests.deleteEventRequests(requests.stepRequests());
    StepRequest request = requests.createStepRequest(stopped, StepRequest.STEP_LINE, depth);
    for (String name : List.of("java.*", "javax.*", "jdk.*", "sun.*", "com.sun.*", "org.springframework.*", "org.apache.*", "org.junit.*")) request.addClassExclusionFilter(name);
    request.addCountFilter(1);
    request.enable();
    resume();
  }

  /** The project file a class comes from, or nothing for libraries. */
  static String source(Location place) {
    String relative;
    try { relative = place.sourcePath().replace('\\', '/'); } catch (AbsentInformationException none) { return ""; }
    return sources.computeIfAbsent(relative, name -> {
      if (name.startsWith("java/") || name.startsWith("jdk/")) return "";
      Set<String> skipped = Set.of("node_modules", ".git", "target", "build", ".gradle");
      String[] found = {""};
      try {
        Files.walkFileTree(root[0], new SimpleFileVisitor<>() {
          public FileVisitResult preVisitDirectory(Path folder, java.nio.file.attribute.BasicFileAttributes info) {
            return !folder.equals(root[0]) && skipped.contains(folder.getFileName().toString()) ? FileVisitResult.SKIP_SUBTREE : FileVisitResult.CONTINUE;
          }
          public FileVisitResult visitFile(Path file, java.nio.file.attribute.BasicFileAttributes info) {
            if (!file.endsWith(Path.of(name))) return FileVisitResult.CONTINUE;
            found[0] = file.toString();
            return FileVisitResult.TERMINATE;
          }
          public FileVisitResult visitFileFailed(Path file, IOException error) { return FileVisitResult.CONTINUE; }
        });
      } catch (IOException ignored) { /* no source to show */ }
      return found[0];
    });
  }

  // --- values --------------------------------------------------------------------------
  static List<Object> variables(Object target) throws Exception {
    Map<String, Value> found = new LinkedHashMap<>();
    if (target instanceof Scope scope) {
      StackFrame frame = scope.thread().frame(scope.depth());
      if (frame.thisObject() != null) found.put("this", frame.thisObject());
      try { for (LocalVariable item : frame.visibleVariables()) found.put(item.name(), frame.getValue(item)); }
      catch (AbsentInformationException none) { say("Questa classe è compilata senza i nomi delle variabili (manca -g).\n"); }
    } else if (target instanceof ArrayReference array) {
      for (int i = 0; i < Math.min(array.length(), 200); i++) found.put("[" + i + "]", array.getValue(i));
    } else if (target instanceof ObjectReference object) {
      List<Value> items = elements(object);
      if (items != null) for (int i = 0; i < items.size(); i++) found.put("[" + i + "]", items.get(i));
      else for (Field field : object.referenceType().allFields()) if (!field.isStatic()) found.putIfAbsent(field.name(), object.getValue(field));
    }
    List<Object> rows = new ArrayList<>();
    for (Map.Entry<String, Value> item : found.entrySet()) {
      Value value = item.getValue();
      rows.add(map("name", item.getKey(), "value", show(value), "type", value == null ? "" : brief(value.type().name()), "variablesReference", expandable(value) ? handle(value) : 0));
    }
    return rows;
  }

  static boolean expandable(Value value) { return value instanceof ObjectReference && !(value instanceof StringReference) && !boxed(value); }
  static boolean boxed(Value value) { return value instanceof ObjectReference item && Set.of("java.lang.Integer", "java.lang.Long", "java.lang.Double", "java.lang.Boolean", "java.lang.Float", "java.lang.Short", "java.lang.Byte", "java.lang.Character").contains(item.referenceType().name()); }
  static String brief(String name) { return name.substring(name.lastIndexOf('.') + 1); }

  static Value call(ObjectReference target, String name, String signature, List<Value> arguments) throws Exception {
    Method method = ((ClassType) target.referenceType()).concreteMethodByName(name, signature);
    return method == null ? null : target.invokeMethod(stopped, method, arguments, ObjectReference.INVOKE_SINGLE_THREADED);
  }

  /** The elements of a collection or a map, instead of its internals. */
  static List<Value> elements(ObjectReference object) {
    if (!(object.referenceType() instanceof ClassType type)) return null;
    boolean collection = type.allInterfaces().stream().anyMatch(item -> item.name().equals("java.util.Collection"));
    boolean mapping = type.allInterfaces().stream().anyMatch(item -> item.name().equals("java.util.Map"));
    if (!collection && !mapping) return null;
    try {
      ObjectReference source = mapping ? (ObjectReference) call(object, "entrySet", "()Ljava/util/Set;", List.of()) : object;
      Value array = call(source, "toArray", "()[Ljava/lang/Object;", List.of());
      ArrayReference items = (ArrayReference) array;
      return items.length() == 0 ? List.of() : items.getValues(0, Math.min(items.length(), 200));
    } catch (Exception error) { return null; }
  }

  static String show(Value value) {
    if (value == null) return "null";
    if (value instanceof StringReference text) return "\"" + text.value() + "\"";
    if (value instanceof CharValue) return "'" + value + "'";
    if (value instanceof PrimitiveValue || value instanceof VoidValue) return value.toString();
    if (value instanceof ArrayReference array) return brief(array.type().name()).replace("[]", "[" + array.length() + "]");
    ObjectReference object = (ObjectReference) value;
    try {
      if (call(object, "toString", "()Ljava/lang/String;", List.of()) instanceof StringReference text) return text.value();
    } catch (Exception ignored) { /* a plain description is enough */ }
    return brief(object.referenceType().name()) + "@" + object.uniqueID();
  }

  /** Expressions made of names, fields, indexes, calls, literals and comparisons. */
  static class Evaluator {
    final Frame frame; final String text; int at = 0;
    Evaluator(Frame frame, String text) { this.frame = frame; this.text = text.trim(); }

    Value run() throws Exception {
      Value left = value();
      space();
      if (at == text.length()) return left;
      for (String operator : List.of("==", "!=", "<=", ">=", "<", ">", "+", "-", "*", "/", "%", "&&", "||")) if (text.startsWith(operator, at)) {
        at += operator.length();
        Value right = value();
        space();
        if (at < text.length()) break;
        return combine(left, operator, right);
      }
      throw new IllegalArgumentException("Espressione troppo complessa: usa nomi, campi, metodi, indici e un solo operatore.");
    }

    VirtualMachine vm() { return frame.thread().virtualMachine(); }
    void space() { while (at < text.length() && Character.isWhitespace(text.charAt(at))) at++; }
    boolean take(char c) { space(); if (at < text.length() && text.charAt(at) == c) { at++; return true; } return false; }
    String name() { space(); int from = at; while (at < text.length() && Character.isJavaIdentifierPart(text.charAt(at))) at++; if (from == at) throw new IllegalArgumentException("Espressione non valida."); return text.substring(from, at); }

    Value value() throws Exception {
      space();
      if (at >= text.length()) throw new IllegalArgumentException("Espressione incompleta.");
      char c = text.charAt(at);
      Value result;
      if (c == '"') { int end = text.indexOf('"', at + 1); if (end < 0) throw new IllegalArgumentException("Manca una virgoletta."); result = vm().mirrorOf(text.substring(at + 1, end)); at = end + 1; }
      else if (Character.isDigit(c) || c == '-') {
        int from = at++; while (at < text.length() && (Character.isLetterOrDigit(text.charAt(at)) || text.charAt(at) == '.')) at++;
        String digits = text.substring(from, at);
        return digits.contains(".") ? vm().mirrorOf(Double.parseDouble(digits)) : digits.endsWith("L") ? vm().mirrorOf(Long.parseLong(digits.substring(0, digits.length() - 1))) : vm().mirrorOf(Integer.parseInt(digits));
      }
      else {
        String name = name();
        switch (name) { case "true": return vm().mirrorOf(true); case "false": return vm().mirrorOf(false); case "null": return null; default: }
        ObjectReference self = stack().thisObject();
        if (take('(')) result = invoke(self, stack().location().declaringType(), name, arguments());
        else if (name.equals("this")) result = self;
        else result = variable(name, self);
      }
      while (true) {
        if (take('.')) {
          String name = name();
          if (result == null) throw new IllegalArgumentException(name + ": il valore prima è null.");
          if (take('(')) result = invoke((ObjectReference) result, null, name, arguments());
          else if (result instanceof ArrayReference array && name.equals("length")) result = vm().mirrorOf(array.length());
          else { ObjectReference object = (ObjectReference) result; Field field = object.referenceType().fieldByName(name); if (field == null) throw new IllegalArgumentException("Il campo " + name + " non esiste."); result = object.getValue(field); }
        } else if (take('[')) { int index = ((IntegerValue) value()).value(); if (!take(']')) throw new IllegalArgumentException("Manca ]."); result = ((ArrayReference) result).getValue(index); }
        else return result;
      }
    }

    StackFrame stack() throws Exception { return frame.thread().frame(frame.depth()); }

    Value variable(String name, ObjectReference self) throws Exception {
      try { LocalVariable local = stack().visibleVariableByName(name); if (local != null) return stack().getValue(local); } catch (AbsentInformationException ignored) { /* try the fields */ }
      ReferenceType type = stack().location().declaringType();
      Field field = type.fieldByName(name);
      if (field == null) throw new IllegalArgumentException(name + " non esiste qui.");
      return field.isStatic() ? type.getValue(field) : self.getValue(field);
    }

    List<Value> arguments() throws Exception {
      List<Value> found = new ArrayList<>();
      if (take(')')) return found;
      do found.add(value()); while (take(','));
      if (!take(')')) throw new IllegalArgumentException("Manca ).");
      return found;
    }

    Value invoke(ObjectReference target, ReferenceType type, String name, List<Value> arguments) throws Exception {
      ReferenceType owner = target != null ? target.referenceType() : type;
      Exception last = null;
      for (Method method : owner.methodsByName(name)) {
        if (method.argumentTypeNames().size() != arguments.size() || method.isAbstract()) continue;
        try {
          if (method.isStatic()) return ((ClassType) owner).invokeMethod(frame.thread(), method, arguments, ClassType.INVOKE_SINGLE_THREADED);
          if (target == null) continue;
          return target.invokeMethod(frame.thread(), method, arguments, ObjectReference.INVOKE_SINGLE_THREADED);
        } catch (InvocationException thrown) { throw new IllegalStateException(thrown.exception().referenceType().name() + message(thrown.exception())); }
        catch (InvalidTypeException | ClassNotLoadedException wrong) { last = wrong; }
      }
      throw new IllegalArgumentException(last != null ? "Gli argomenti di " + name + " non hanno il tipo giusto." : "Il metodo " + name + " con " + arguments.size() + " argomenti non esiste.");
    }

    Value combine(Value a, String operator, Value b) {
      if (operator.equals("+") && (a instanceof StringReference || b instanceof StringReference)) return vm().mirrorOf(plain(a) + plain(b));
      if (a instanceof BooleanValue x && b instanceof BooleanValue y && operator.length() == 2 && "&&||".contains(operator)) return vm().mirrorOf(operator.equals("&&") ? x.value() && y.value() : x.value() || y.value());
      if (!(a instanceof PrimitiveValue x && b instanceof PrimitiveValue y) || a instanceof BooleanValue) {
        if (operator.equals("==")) return vm().mirrorOf(Objects.equals(a, b));
        if (operator.equals("!=")) return vm().mirrorOf(!Objects.equals(a, b));
        throw new IllegalArgumentException("Questo operatore vale solo tra numeri.");
      }
      double p = x.doubleValue(), q = y.doubleValue();
      switch (operator) {
        case "==": return vm().mirrorOf(p == q); case "!=": return vm().mirrorOf(p != q); case "<": return vm().mirrorOf(p < q);
        case ">": return vm().mirrorOf(p > q); case "<=": return vm().mirrorOf(p <= q); case ">=": return vm().mirrorOf(p >= q); default:
      }
      boolean whole = !(a instanceof DoubleValue || a instanceof FloatValue || b instanceof DoubleValue || b instanceof FloatValue);
      long m = x.longValue(), n = y.longValue();
      if (whole && n == 0 && "/%".contains(operator)) throw new IllegalArgumentException("Divisione per zero.");
      switch (operator) {
        case "+": return whole ? vm().mirrorOf(m + n) : vm().mirrorOf(p + q); case "-": return whole ? vm().mirrorOf(m - n) : vm().mirrorOf(p - q);
        case "*": return whole ? vm().mirrorOf(m * n) : vm().mirrorOf(p * q); case "/": return whole ? vm().mirrorOf(m / n) : vm().mirrorOf(p / q);
        case "%": return whole ? vm().mirrorOf(m % n) : vm().mirrorOf(p % q); default: throw new IllegalArgumentException("Operatore non valido.");
      }
    }
    String plain(Value value) { return value instanceof StringReference text ? text.value() : show(value); }
  }

  // --- JSON -----------------------------------------------------------------------------
  static class Json {
    final String text; int at = 0;
    Json(String text) { this.text = text; }
    void space() { while (at < text.length() && text.charAt(at) <= ' ') at++; }

    Object read() {
      space();
      char c = text.charAt(at);
      if (c == '{') {
        Map<String, Object> result = new LinkedHashMap<>();
        for (at++, space(); text.charAt(at) != '}'; space()) { if (text.charAt(at) == ',') { at++; continue; } String key = (String) read(); space(); at++; result.put(key, read()); }
        at++;
        return result;
      }
      if (c == '[') {
        List<Object> result = new ArrayList<>();
        for (at++, space(); text.charAt(at) != ']'; space()) { if (text.charAt(at) == ',') { at++; continue; } result.add(read()); }
        at++;
        return result;
      }
      if (c == '"') {
        StringBuilder result = new StringBuilder();
        for (at++; text.charAt(at) != '"'; at++) {
          if (text.charAt(at) != '\\') { result.append(text.charAt(at)); continue; }
          char next = text.charAt(++at);
          if (next == 'u') { result.append((char) Integer.parseInt(text.substring(at + 1, at + 5), 16)); at += 4; }
          else result.append(switch (next) { case 'n' -> '\n'; case 't' -> '\t'; case 'r' -> '\r'; case 'b' -> '\b'; case 'f' -> '\f'; default -> next; });
        }
        at++;
        return result.toString();
      }
      int from = at;
      while (at < text.length() && ",]} \n\r\t".indexOf(text.charAt(at)) < 0) at++;
      String word = text.substring(from, at);
      return switch (word) { case "true" -> true; case "false" -> false; case "null" -> null; default -> Double.valueOf(word); };
    }

    static String write(Object value) {
      if (value instanceof Map<?, ?> items) return items.entrySet().stream().map(item -> quote(String.valueOf(item.getKey())) + ":" + write(item.getValue())).collect(Collectors.joining(",", "{", "}"));
      if (value instanceof Collection<?> items) return items.stream().map(Json::write).collect(Collectors.joining(",", "[", "]"));
      if (value instanceof Double number && number == Math.rint(number)) return String.valueOf(number.longValue());
      return value == null || value instanceof Number || value instanceof Boolean ? String.valueOf(value) : quote(String.valueOf(value));
    }
    static String quote(String text) {
      StringBuilder result = new StringBuilder("\"");
      for (char c : text.toCharArray()) {
        if (c == '"' || c == '\\') result.append('\\').append(c);
        else if (c < ' ') result.append(String.format("\\u%04x", (int) c));
        else result.append(c);
      }
      return result.append('"').toString();
    }
  }
}
