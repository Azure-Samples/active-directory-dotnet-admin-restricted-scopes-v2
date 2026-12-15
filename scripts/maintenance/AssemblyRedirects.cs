// Read CLR metadata only: no assembly loading, probing, or package code execution.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text.Json;

var identities = new Dictionary<string, (Version Version, string Token)>(StringComparer.OrdinalIgnoreCase);
var references = new List<(string Name, Version Version, string Token)>();
foreach (string path in JsonSerializer.Deserialize<string[]>(Console.In.ReadToEnd()))
{
    using var file = File.OpenRead(path);
    using var pe = new PEReader(file);
    var reader = pe.GetMetadataReader();
    var assembly = reader.GetAssemblyDefinition();
    if (!assembly.Culture.IsNil) throw new InvalidDataException("Unsupported localized assembly");
    identities.Add(reader.GetString(assembly.Name), (assembly.Version,
        Token(reader.GetBlobBytes(assembly.PublicKey), true)));
    foreach (var handle in reader.AssemblyReferences)
    {
        var r = reader.GetAssemblyReference(handle);
        references.Add((reader.GetString(r.Name), r.Version,
            Token(reader.GetBlobBytes(r.PublicKeyOrToken), (r.Flags & AssemblyFlags.PublicKey) != 0)));
    }
}

var redirects = new SortedDictionary<string, string[]>(StringComparer.Ordinal);
foreach (var r in references)
{
    if (!identities.TryGetValue(r.Name, out var actual) || actual.Version == r.Version) continue;
    if (r.Token.Length != 16 || actual.Token != r.Token || actual.Version < r.Version)
        throw new InvalidDataException("Unsupported assembly identity conflict");
    redirects[r.Name] = new[] { actual.Version.ToString(), actual.Token };
}
Console.Write(JsonSerializer.Serialize(redirects));

static string Token(byte[] key, bool full)
{
    if (full && key.Length != 0)
        key = SHA1.HashData(key).TakeLast(8).Reverse().ToArray(); // CLR public key token format
    return Convert.ToHexString(key).ToLowerInvariant();
}
